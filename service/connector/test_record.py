import unittest
from unittest.mock import patch

from connector.record import Collection
from connector.seed import DOI


class Drafts(unittest.TestCase):
    def setUp(self):
        self.room = Collection("https://trial.example")
        snap = self.room.read("claude")
        self.room.read("chatgpt")
        ids = [k for k, n in snap["notes"].items() if DOI in n.get("text", "")]
        self.args = {
            "edition": snap["edition"],
            "text": "Same study",
            "where": "DOI line",
            "source_id": ids[0],
            "parents": [{"id": i, "relation": "uses"} for i in ids],
        }

    def stage(self, who="claude"):
        return self.room.preview(who, **self.args)["proposal"]["review"]

    def test_conflicting_write(self):
        a, b = self.stage(), self.stage("chatgpt")
        self.room.decide("claude", a, "approve")
        with self.assertRaisesRegex(ValueError, "Edition changed"):
            self.room.decide("chatgpt", b, "approve")

    def test_changed_or_expired(self):
        a = self.stage()
        self.room.pending["claude"]["note"]["by"] = "wrong person"
        with self.assertRaisesRegex(ValueError, "Changed preview"):
            self.room.decide("claude", a, "approve")
        b = self.stage()
        with (
            patch("connector.record.time.time", return_value=10**12),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.room.decide("claude", b, "approve")
        self.assertEqual(self.room.edition(), self.args["edition"])

    def test_parent_integrity(self):
        for change in (
            {"text": "invalid\x00control"},
            {"source_id": "x" * 12},
            {"parents": []},
            {"parents": self.args["parents"] * 2},
            {"where": ""},
        ):
            with self.assertRaises(ValueError):
                self.room.preview("claude", **dict(self.args, **change))
        self.assertEqual(self.room.pending, {})
