import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from verify import release_commit

from verify import calculated, check, included, ROOT, SERVICES


class Verification(unittest.TestCase):
    def test_mismatch(self):
        with TemporaryDirectory() as d:
            root = Path(d).resolve()
            p = root / "server.py"
            p.write_bytes(b"test")
            digest = calculated(root, ["server.py"])
            row = dict(schema=1,component="service",commit="1"*40,files=1,source_sha256=digest)
            check(row, "service", "1"*40, digest, 1)
            p.write_bytes(b"changed")
            self.assertNotEqual(digest, calculated(root, ["server.py"]))
            for field in row:
                with self.assertRaises(SystemExit):
                    check(dict(row, **{field:"changed"}), "service", "1"*40, digest, 1)

    def test_reuse_requires_identical_git_tree(self):
        head, pin = "1"*40, "2"*40
        self.assertEqual(release_commit("website", head, None), head)
        with patch("verify.git", side_effect=["same", "same", "old", "changed"]):
            self.assertEqual(release_commit("service", head, pin), pin)
            with self.assertRaises(SystemExit):
                release_commit("service", head, pin)
        with self.assertRaises(SystemExit):
            release_commit("service", head, "main")

    def test_new_paths(self):
        for name in SERVICES:
            for path in ("templates/new.html", "start.sh", "scripts/new.rb"):
                self.assertTrue(included(name, path))

    def test_components(self):
        for component in SERVICES:
            listing = json.loads((ROOT/component/"source-files.json").read_text())
            self.assertIn('source_release.py', listing)
            self.assertIn('foundation/auth.py' if component=='service' else 'publisher.py', listing)
            self.assertNotIn('pilot-settings.json', listing)
            self.assertNotIn('deployment.json', listing)
            self.assertEqual(len(set(listing)),len(listing))
