"""Local review client. Only the public verification key belongs on the test host."""

import argparse
import base64
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def sign(key, origin, **action):
    raw = json.dumps(
        dict(origin=origin, at=int(time.time()), nonce=secrets.token_hex(16), **action),
        separators=(",", ":"),
    ).encode()
    return raw, base64.b64encode(key.sign(raw)).decode()


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument(
        "action", choices=("init", "status", "pair", "remember", "disconnect", "approve", "refuse")
    )
    a.add_argument("who", nargs="?", choices=("claude", "chatgpt"))
    a.add_argument("reference", nargs="?")
    args = a.parse_args()
    path = Path(os.environ["TRIAL_KEY"])
    if args.action == "init":
        key = Ed25519PrivateKey.generate()
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            out.write(key.private_bytes_raw())
        print(base64.b64encode(key.public_key().public_bytes_raw()).decode())
        return
    origin = os.environ["TRIAL_ORIGIN"].rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" and parsed.hostname != "127.0.0.1":
        raise SystemExit("Only HTTPS or local development")
    key = Ed25519PrivateKey.from_private_bytes(path.read_bytes())
    content, sig = sign(key, origin, action=args.action, who=args.who, reference=args.reference)
    response = httpx.post(
        origin + "/operator",
        content=content,
        headers={"X-Trial-Signature": sig},
        timeout=75,
        follow_redirects=False,
    )
    result = response.json()
    if "collection" in result:
        record = result.pop("collection")
        backup = path.parent / (record["edition"] + ".json")
        if not backup.exists():
            with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                json.dump(record, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    response.raise_for_status()


if __name__ == "__main__":
    main()
