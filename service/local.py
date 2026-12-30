"""Disposable loopback Swarm with the public starting collection and no mail transport."""
import argparse
import base64
from pathlib import Path
import secrets
import time
from tempfile import TemporaryDirectory

import uvicorn
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from foundation import baseline, search
from foundation.server import build
from foundation.store import Store
from swarm.commons import require


def demo(origin, folder, deliver):
    """Only a new SQLite file. Never open or migrate an existing instance."""
    data = folder / "example.sqlite"
    journal = folder / "journal.sqlite"
    data.touch(mode=0o600, exist_ok=False)
    key = secrets.token_urlsafe(48)
    signer = Ed25519PrivateKey.generate()
    public = base64.b64encode(signer.public_key().public_bytes_raw())
    initial = Store(origin, data, key)
    with initial.tx() as db:
        # The production migration expects historical pilot receipts. A new
        # installation starts at the published baseline, with no such history.
        db.run("DELETE FROM private_beta WHERE kind='note'")
        db.run("DELETE FROM swarm_terms")
        db.put("foundation", "day-zero", dict(baseline.START, at=int(time.time())))
        db.put("meta", "seed", baseline.BASE["edition"])
        db.append_batch(baseline.BASE["notes"].values())
        search.apply_context(db, baseline.BASE["context"])
        db.verify_head()
        require(db.record()["edition"] == baseline.BASE["edition"], "Unexpected data")
    Store(origin, data, key, journal=journal, maintenance="enable",
          expected=baseline.BASE["edition"])
    return build(origin, public, data, key, deliver=deliver,
                 journal=journal, foundational=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    port = parser.parse_args().port
    origin = f"http://127.0.0.1:{port}"
    with TemporaryDirectory() as folder:
        def local_delivery(address, app, code):
            print("Local sign-in code (no email sent):", code, flush=True)
        print("Preparing a temporary copy of the public research…", flush=True)
        app = demo(origin, Path(folder), local_delivery)
        print(f"Local only: {origin}/start and {origin}/mcp", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)


if __name__ == "__main__":
    main()
