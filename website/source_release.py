"""Measure a fixed set of source files. No credentials, user files or request paths."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent


def measure(root, paths):
    sums = {}
    for path in paths:
        p = root / path
        if p.is_symlink() or root not in p.resolve().parents:
            raise ValueError("Invalid release path")
        sums[path] = hashlib.sha256(p.read_bytes()).hexdigest()
    data = json.dumps(sums, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=2)
def report(component):
    lock = json.loads((ROOT / "source-files.json").read_text())
    digest = measure(ROOT, lock)
    version = ROOT / "deployment.json"
    deployment = json.loads(version.read_text()) if version.exists() else {}
    result = {"component": component, "source_sha256": digest, "files": len(lock),
              "schema": 1, "scope": "Listed source files only. Self-reported by the service."}
    for name, value in (("commit", deployment.get("commit")),
                        ("render_commit", os.getenv("RENDER_GIT_COMMIT"))):
        if value and re.fullmatch("[0-9a-f]{40}", value):
            result[name] = value
    repo = deployment.get("repository", "")
    if "commit" in result and re.fullmatch(r"[A-Za-z0-9-]+/longevity-swarm", repo):
        result["source"] = f"https://github.com/{repo}/tree/{result['commit']}"
        result["verification"] = result["source"].replace("/tree/", "/blob/") + "/VERIFY.md"
    return result


if __name__ == "__main__":
    # Executed before installing a deployment, never inside a participant request.
    path = ROOT / "deployment.json"
    if path.exists():
        info = json.loads(path.read_text())
        measured = report(info["component"])
        if "commit" not in measured or measured["source_sha256"] != info["source_sha256"]:
            raise SystemExit("Deployment source differs from the selected public release")
        print("Source check passed", measured["component"], measured["commit"], measured["source_sha256"])
