"""Sign administrator requests for the research service."""
import base64
import json
import secrets
import time


def sign(key, origin, **action):
    raw = json.dumps(
        dict(origin=origin, at=int(time.time()), nonce=secrets.token_hex(16), **action),
        separators=(",", ":"),
    ).encode()
    return raw, base64.b64encode(key.sign(raw)).decode()
