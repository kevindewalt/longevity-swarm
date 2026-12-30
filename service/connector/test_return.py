"""Exercise restart, stale copies and scope without real accounts."""

import secrets
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from connector.pairing import Pairing
from connector.record import Collection
from connector.seed import DOI, seed
from connector.test_service import Harness


class Visit(unittest.TestCase):
    def test_return(self):
        room = Collection("https://trial.example")
        original = room.read("claude")
        room.remember("claude", original["edition"])
        room.read("chatgpt")
        sources = [k for k, n in original["notes"].items() if DOI in n.get("text", "")]
        proposal = room.preview(
            "chatgpt",
            original["edition"],
            "One article.",
            [{"id": i, "relation": "uses"} for i in sources],
            sources[0],
            "Page 3",
        )["proposal"]
        room.decide("chatgpt", proposal["review"], "approve")
        new = room.read("claude")
        self.assertEqual(new["since_confirmed_visit"]["added"], [proposal["id"]])
        self.assertEqual(room.read("claude"), new)
        with self.assertRaises(ValueError):
            room.remember("claude", original["edition"])
        self.assertEqual(room.read("claude"), new)
        room.remember("claude", new["edition"])
        self.assertEqual(room.read("claude")["since_confirmed_visit"]["added"], [])
        self.assertIsNone(room.read("chatgpt")["since_confirmed_visit"])

    def test_restore(self):
        import sqlite3

        from connector.storage import State

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "restore.db"
            secret = secrets.token_urlsafe(32)

            def open_state(origin="https://trial.example", material=secret):
                room = Collection(origin)
                state = State(room, Pairing(origin), {}, [], material, local=path)
                return room, state

            r, state = open_state()
            with state.transaction():
                r.read("claude")
                r.remember("claude", r.edition())
            copy, s = open_state()
            self.assertEqual(r.instance, copy.instance)
            self.assertEqual(r.confirmed, copy.confirmed)
            with self.assertRaises(ValueError):
                open_state("https://elsewhere.example")
            with self.assertRaises(ValueError):
                open_state(material=secrets.token_urlsafe(32))
            with self.assertRaises(RuntimeError), s.transaction():
                copy.confirmed.clear()
                raise RuntimeError("aborted")
            again, _ = open_state()
            self.assertEqual(again.confirmed, r.confirmed)
            with sqlite3.connect(path) as db:
                db.execute("UPDATE swarm_return SET payload = ? WHERE singleton=1", (b"invalid",))
            with self.assertRaises(ValueError):
                open_state()


class Restart(Harness):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.storage = {"material": secrets.token_urlsafe(40), "local": Path(cls.temp.name) / "test.db"}
        super().setUpClass()
        cls.addClassCleanup(cls.temp.cleanup)

    def restart(self):
        old = self.op()
        port = urlsplit(self.url).port
        self.tearDownClass()
        self.start(port)
        current = self.op()
        self.assertNotEqual(old["boot"], current["boot"])
        for field in ("instance", "registrations", "collection", "connected", "confirmed", "decisions"):
            self.assertEqual(old[field], current[field], field)
        self.assertFalse(current["pending"])

    def test_both_sessions(self):
        reader = self.connect("chatgpt")
        other = self.connect("claude")
        first = self.ask(reader, args={"guide": self.url + "/start"})
        self.op("remember", "chatgpt", first["edition"])
        self.op("remember", "claude", first["edition"], 409)
        self.ask(other)
        source = next(k for k, n in first["notes"].items() if "source" in n)
        draft = {
            "edition": first["edition"],
            "text": "Separate reports.",
            "parents": [{"id": source, "relation": "uses"}],
            "source_id": source,
            "where": "DOI",
        }
        denied = self.ask(other, "preview_note", draft)["proposal"]["id"]
        self.op("refuse", "claude", self.op()["pending"]["claude"]["review"])
        self.restart()
        self.assertFalse(self.ask(other, "check_receipt")["receipts"][0]["visible"])
        accepted = self.ask(other, "preview_note", dict(draft, text="Check the DOI."))["proposal"]["id"]
        self.op("approve", "claude", self.op()["pending"]["claude"]["review"])
        self.restart()
        self.ask(reader, args={"guide": "https://another.example/start"}, error=True)
        returned = self.ask(reader)
        self.assertEqual(
            returned["since_confirmed_visit"], {"edition": first["edition"], "added": [accepted]}
        )
        self.assertEqual(returned, self.ask(reader))
        self.assertNotIn(denied, returned["notes"])
        self.assertEqual(self.client.get("/notes.json").json(), seed())
        self.assertNotIn(accepted, self.client.get("/start").text)
        self.op("disconnect", "chatgpt")
        self.restart()
        self.assertEqual(
            self.client.get("/mcp", headers={"Authorization": "Bearer " + reader}).status_code, 401
        )
        self.assertEqual(self.ask(other)["edition"], returned["edition"])
        disk = self.storage["local"].read_bytes()
        for private in (reader, other, accepted, returned["edition"], "Check the DOI."):
            self.assertNotIn(private.encode(), disk)
