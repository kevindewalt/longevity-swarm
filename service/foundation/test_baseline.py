"""Exercise the real day-zero file separately from the tiny legacy fixtures."""
import json
import unittest

from foundation import open_data
from swarm.commons import bundle


class StartingPoint(unittest.TestCase):
    # Principles 2, 5, 7 and 9. One canonical graph, source attribution intact.
    def test_single_credit(self):
        data = open_data.BASE
        notes = data["notes"]
        self.assertEqual({n["by"] for n in notes.values()}, {"Foundational Swarm Data"})
        self.assertEqual(len(notes), 7195)
        self.assertEqual(bundle(notes.values()), dict(notes=notes, edition=data["edition"]))
        self.assertEqual(sum("question" in n for n in notes.values()), 50)
        self.assertEqual(len(set(data["reference_ids"])), 6811)
        self.assertEqual(sum(len(n.get("links", {})) for n in notes.values()), 4717)
        self.assertEqual(set(data["previous"].values()), notes.keys())
        self.assertFalse(notes.keys() & data["previous"].keys())
        self.assertTrue(data["context"].keys() <= notes.keys())
        self.assertEqual(sum(bool(c.get("archive")) for c in data["context"].values()), 100)
        self.assertNotIn("simulated test", json.dumps(notes).lower())

    def test_types_and_citations_survive_changed_ids(self):
        from foundation import baseline, search
        data = baseline.BASE
        self.assertEqual(baseline.START["research_notes"], 334)
        for old, new in data["previous"].items():
            self.assertEqual(baseline.canonical(old[:12]), new)
            self.assertEqual(baseline.canonical(old), new)
            self.assertEqual(baseline.canonical(new), new)
            self.assertEqual(search.reference(data["notes"][new]), new in baseline.REFERENCES)
        for info in data["context"].values():
            for field in ("use", "version", "notice", "disclosure"):
                if info.get(field):
                    self.assertIn(info[field], data["notes"])
