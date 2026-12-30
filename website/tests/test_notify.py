"""Individual agency and scale. No real email or network access."""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import landing
import notify


class Notifications(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        env = patch.dict(os.environ, {
            "EARLY_ACCESS_TEST_TO": "owner@example.org",
            "EARLY_ACCESS_RESEND_KEY": "fixture",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        provider = patch.object(notify, "deliver", return_value="accepted-id")
        self.send = provider.start()
        self.addCleanup(provider.stop)

    def test_owner_only_without_waitlist(self):
        self.assertEqual(notify.send(self.data), "accepted")
        self.assertFalse((self.data / "early-access/requests.sqlite").exists())
        message = self.send.call_args.args[0]
        self.assertEqual(message["to"], ["owner@example.org"])
        self.assertIn("[Test]", message["subject"])
        self.assertIn("https://longevityswarm.com/", message["text"])
        self.assertEqual(notify.send(self.data), "held")
        self.send.assert_called_once()

    def test_approved_single_signup(self):
        address = "Person+tag@example.org"
        self.assertEqual(landing.submit(self.data, {"email": address}, "test")[0], 200)
        self.assertEqual(notify.send(self.data, address), "closed")
        os.environ["EARLY_ACCESS_OPEN"] = "yes"
        self.assertEqual(notify.send(self.data, address), "closed")
        os.environ["EARLY_ACCESS_REPLY_TO"] = "reply@example.org"
        self.assertEqual(notify.send(self.data, address), "closed")
        os.environ["EARLY_ACCESS_VERIFIED"] = "yes"
        self.assertEqual(notify.send(self.data, "absent@example.org"), "missing")
        self.send.assert_not_called()
        self.assertEqual(notify.send(self.data, address.lower()), "accepted")
        self.assertEqual(notify.send(self.data, address), "held")
        self.send.assert_called_once()
        msg, token = self.send.call_args.args
        self.assertEqual(msg["to"], [address])
        self.assertNotIn("[Test]", msg["subject"])
        self.assertNotIn(address, token)
        self.assertEqual(msg["reply_to"], "reply@example.org")
        self.assertTrue(msg["from"].endswith("@mail.longevityswarm.com>"))

    def test_uncertain_delivery_stops_and_preserves_request(self):
        address = "one@example.org"
        landing.submit(self.data, {"email": address}, "test")
        os.environ.update(EARLY_ACCESS_OPEN="yes", EARLY_ACCESS_REPLY_TO="reply@example.org",
                          EARLY_ACCESS_VERIFIED="yes")
        self.send.side_effect = TimeoutError
        self.assertEqual(notify.send(self.data, address), "unknown")
        self.assertEqual(notify.send(self.data, address), "held")
        self.send.assert_called_once()
        with closing(landing.database(self.data)) as db:
            self.assertEqual(db.execute("SELECT email FROM requests").fetchall(), [(address,)])

    def test_bad_config(self):
        for value in ("", "a@example.org,b@example.org", "a@example.org\nBcc: b@example.org"):
            os.environ["EARLY_ACCESS_TEST_TO"] = value
            self.assertEqual(notify.send(self.data), "closed")
        del os.environ["EARLY_ACCESS_RESEND_KEY"]
        os.environ["EARLY_ACCESS_TEST_TO"] = "owner@example.org"
        self.assertEqual(notify.send(self.data), "closed")
        self.send.assert_not_called()


    def test_verified_rehearsal_does_not_open_access(self):
        self.assertEqual(notify.send(self.data), "accepted")
        os.environ.update(EARLY_ACCESS_VERIFIED="yes", EARLY_ACCESS_REPLY_TO="reply@example.org")
        self.assertEqual(notify.send(self.data), "accepted")
        self.assertEqual(notify.send(self.data, "other@example.org"), "closed")
        test, verified = self.send.call_args_list
        self.assertNotEqual(test.args[1], verified.args[1])
        self.assertTrue(verified.args[0]["from"].endswith("@mail.longevityswarm.com>"))
        self.assertEqual(verified.args[0]["to"], ["owner@example.org"])


class Transport(unittest.TestCase):
    @patch.dict(os.environ, {"EARLY_ACCESS_RESEND_KEY": "fixture"}, clear=True)
    @patch("notify.http.client.HTTPSConnection")
    def test_resend_receipt_and_refusal(self, connect):
        from io import BytesIO
        import json
        conn = connect.return_value
        reply = BytesIO(b'{"id":"receipt"}')
        reply.status = 200
        conn.getresponse.return_value = reply
        msg = {"to": ["owner@example.org"]}
        self.assertEqual(notify.deliver(msg, "token"), "receipt")
        connect.assert_called_once_with("api.resend.com", timeout=12)
        method, path, body, headers = conn.request.call_args.args
        self.assertEqual((method, path, json.loads(body)), ("POST", "/emails", msg))
        self.assertEqual(headers["Idempotency-Key"], "token")
        self.assertEqual(headers["Authorization"], "Bearer fixture")
        reply.status = 403
        with self.assertRaises(OSError):
            notify.deliver(msg, "token")
        self.assertEqual(conn.close.call_count, 2)


class Confirmations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        env = patch.dict(os.environ, {
            "EARLY_ACCESS_TEST_TO": "owner@example.org",
            "EARLY_ACCESS_RESEND_KEY": "fixture",
            "EARLY_ACCESS_REPLY_TO": "reply@example.org",
            "EARLY_ACCESS_VERIFIED": "yes",
            "EARLY_ACCESS_CONFIRM": "yes",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        provider = patch.object(notify, "deliver", return_value="accepted-id")
        self.send = provider.start()
        self.addCleanup(provider.stop)

    def signup(self, address):
        status, body = landing.submit(self.data, {"email": address}, "confirmation-test")
        self.assertEqual(status, 200)
        return body["receipt"]

    def test_confirmation_and_launch_are_independent(self):
        address = "Someone+tag@example.org"
        receipt = self.signup(address)
        self.signup(address.lower())
        landing.submit(self.data, {"receipt": receipt, "roles": ["company"]}, "confirmation-test")
        self.send.assert_not_called()
        self.assertEqual(notify.process_one(self.data), "accepted")
        self.assertEqual(notify.process_one(self.data), "empty")
        self.signup(address)
        self.assertEqual(notify.process_one(self.data), "empty")
        self.assertEqual(notify.send(self.data, address), "closed")
        os.environ["EARLY_ACCESS_OPEN"] = "yes"
        self.assertEqual(notify.send(self.data, address), "accepted")
        confirmation, launch = self.send.call_args_list
        self.assertNotEqual(confirmation.args[1], launch.args[1])
        msg = confirmation.args[0]
        self.assertEqual(msg["to"], [address])
        self.assertIn("on the list", msg["subject"])
        self.assertNotIn("is open", msg["text"])
        self.assertNotIn("company", msg["text"])
        self.assertNotIn(receipt, msg["text"])

    def test_owner_rehearsal_and_no_backfill(self):
        del os.environ["EARLY_ACCESS_VERIFIED"]
        self.signup("older@example.org")
        self.assertEqual(notify.send(self.data, confirmation=True), "accepted")
        self.assertEqual(notify.send(self.data, confirmation=True), "held")
        msg = self.send.call_args.args[0]
        self.assertEqual(msg["to"], ["owner@example.org"])
        self.assertIn("[Test]", msg["subject"])
        self.assertIn("on the list", msg["subject"])
        os.environ["EARLY_ACCESS_VERIFIED"] = "yes"
        self.signup("older@example.org")
        self.assertEqual(notify.process_one(self.data), "empty")
        self.send.assert_called_once()

    def test_timeout_survives_restart_and_removal_cancels(self):
        self.signup("one@example.org")
        self.signup("two@example.org")
        with closing(landing.database(self.data)) as db, db:
            db.execute("DELETE FROM requests WHERE email=?", ("two@example.org",))
        self.send.side_effect = TimeoutError
        self.assertEqual(notify.process_one(self.data), "unknown")
        self.assertEqual(notify.process_one(self.data), "empty")
        self.send.assert_called_once()
        with closing(landing.database(self.data)) as db:
            self.assertEqual(db.execute("SELECT email FROM requests").fetchall(), [("one@example.org",)])

    def test_kill_switch_and_budget(self):
        self.signup("one@example.org")
        self.signup("two@example.org")
        os.environ["EARLY_ACCESS_CONFIRM"] = "no"
        self.assertEqual(notify.process_one(self.data), "closed")
        self.send.assert_not_called()
        os.environ["EARLY_ACCESS_CONFIRM"] = "yes"
        with patch.object(notify, "DAILY_LIMIT", 1):
            self.assertEqual(notify.process_one(self.data), "accepted")
            self.assertEqual(notify.process_one(self.data), "limited")
        self.send.assert_called_once()
