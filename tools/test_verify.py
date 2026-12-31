import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from verify import check_setup_image, release_commit

from verify import calculated, check, included, ROOT, SERVICES


class Verification(unittest.TestCase):
    def test_remote_setup_image(self):
        # Principles 2 and 4. An image already on disk must not hide a broken release.
        origin = SERVICES["service"]
        with patch("verify.urlopen") as fetch, patch("verify.sha256") as hash_bytes:
            response = fetch.return_value.__enter__.return_value
            response.geturl.return_value = origin + "/chatgpt.png"
            response.headers.get_content_type.return_value = "image/png"
            response.read.return_value = b"remote image"
            expected = json.loads((ROOT / "media.json").read_text())["service/foundation/chatgpt.png"]
            hash_bytes.return_value.hexdigest.return_value = expected
            check_setup_image(origin)
            hash_bytes.assert_called_once_with(b"remote image")
            hash_bytes.return_value.hexdigest.return_value = "0" * 64
            with self.assertRaises(SystemExit):
                check_setup_image(origin)
            fetch.side_effect = OSError("Unavailable")
            with self.assertRaises(OSError):
                check_setup_image(origin)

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
            self.assertIn('foundation/auth.py' if component=='service' else 'landing.py', listing)
            self.assertNotIn('pilot-settings.json', listing)
            self.assertNotIn('deployment.json', listing)
            self.assertEqual(len(set(listing)),len(listing))
