"""Individual agency, scale and fallible contributions. No mail or network."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import watch


class Watch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "operator-watch.json"
        self.to = "operator@example.test"
        watch.save(self.path, {"to": self.to})
        self.mail = Mock()

    def test_observation(self):
        def probe(status, data):
            return watch.check(lambda p: (200, b"ready") if p == "/health" else (status, data))
        now = datetime.now(timezone.utc).isoformat()
        live = json.dumps(dict(ok=True, checked_at=now)).encode()
        self.assertEqual(probe(200, live), "healthy")
        self.assertEqual(probe(503, live), "integrity")
        self.assertEqual(probe(200, b'{"ok":false}'), "integrity")
        self.assertEqual(probe(200, b'{"ok":true,"checked_at":"2001-01-01T00:00:00Z"}'), "stale")
        self.assertEqual(probe(200, b"Unexpected response"), "unavailable")
        self.assertEqual(watch.check(lambda _: (502, b"offline")), "unavailable")
        self.assertEqual(watch.check(lambda _: (200, b"maintenance")), "maintenance")
        self.assertEqual(watch.check(Mock(side_effect=TimeoutError)), "unavailable")

    def step(self, t, result="integrity"):
        return watch.tick(self.path, result, t, send=self.mail)

    def test_deploy_restart_and_rearm(self):
        self.step(0, "unavailable")
        self.step(60, "healthy")
        self.step(120)
        self.step(135)
        self.mail.assert_not_called()
        self.assertTrue(self.step(180))
        self.step(240, "healthy")
        self.step(300, "stale")
        self.mail.assert_called_once()
        self.step(360, "healthy")
        self.step(420, "healthy")
        self.step(480, "unavailable")
        self.assertTrue(self.step(540, "unavailable"))
        first, second = self.mail.call_args_list
        self.assertNotEqual(first.args[1], second.args[1])
        self.assertEqual(first.args[0]["to"], [self.to])
        self.assertNotIn("[Test]", first.args[0]["subject"])
        self.assertIn("research service", second.args[0]["text"])

    def test_retry_preserves_message_after_recovery(self):
        self.mail.side_effect = [OSError, "provider-id"]
        self.step(0)
        with self.assertRaises(OSError):
            self.step(60)
        self.assertTrue(self.step(120, "healthy"))
        self.assertEqual(self.mail.call_args_list[0], self.mail.call_args_list[1])
        self.step(180, "healthy")
        self.assertNotIn("incident", json.loads(self.path.read_text()))

    def test_worker_continues_and_test_is_isolated(self):
        with patch.object(watch, "check", return_value="healthy"), patch.object(
            watch.time, "sleep", side_effect=KeyboardInterrupt
        ), self.assertRaises(KeyboardInterrupt):
            watch.worker(self.path.parent)
        saved = self.path.read_bytes()
        self.assertEqual(json.loads(saved)["result"], "healthy")
        watch.drill(self.to, self.mail)
        self.mail.assert_called_once()
        self.assertIn("[Test]", self.mail.call_args.args[0]["subject"])
        self.assertEqual(saved, self.path.read_bytes())
