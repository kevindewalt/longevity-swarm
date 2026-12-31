"""Local host operations. No API for approving notes or marking another person's visit."""

import argparse
import json
import os
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from foundation.signing import sign


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["checkpoint", "archive-review", "erase-archive", "retire", "integrity", "metrics", "feedback", "status", "pair", "enroll", "invite", "disable"])
    p.add_argument("member", nargs="?")
    p.add_argument("code", nargs="?")
    args = p.parse_args()
    origin = os.environ["BETA_ORIGIN"]
    if not origin.startswith("https://") or "/" in origin[8:]:
        raise SystemExit("Use exact HTTPS origin")
    key = Ed25519PrivateKey.from_private_bytes(
        Path(os.environ["BETA_OPERATOR_KEY"]).read_bytes()
    )

    def call(action, member=None, ref=None):
        payload, sig = sign(key, origin, action=action, who=member, reference=ref)
        r = httpx.post(
            origin + "/operator",
            content=payload,
            headers={"X-Trial-Signature": sig},
            timeout=30,
        )
        r.raise_for_status()
        return r.json()

    if args.action == "checkpoint":
        if not args.member:
            p.error("Supply a local checkpoint path")
        path = Path(args.member)
        saved = json.loads(path.read_text()) if path.exists() else None
        current = call("checkpoint", ref=saved)
        import tempfile
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as f:
            json.dump(current, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, path)
        print(json.dumps(current))
        return
    if args.action == "archive-review":
        if args.member or args.code:
            p.error("Archive review takes no arguments.")
        print(json.dumps(call(args.action)))
        return
    if args.action == "erase-archive":
        if not args.member or not args.code:
            p.error("Supply the saved checkpoint and the reviewed archive digest.")
        ref = dict(checkpoint=json.loads(Path(args.member).read_text()), digest=args.code)
        print(json.dumps(call(args.action, ref=ref)))
        return
    if args.action == "retire":
        ref = None
        if args.member or args.code:
            if not (args.member and args.code):
                p.error("Supply both saved checkpoint path and reviewed digest")
            ref = dict(checkpoint=json.loads(Path(args.member).read_text()), digest=args.code)
        print(json.dumps(call("retire", ref=ref)))
        return
    if args.action == "feedback":
        # Raw participant text is data, never terminal commands or reviewer instructions.
        print(json.dumps(call("feedback"), ensure_ascii=True))
        return
    if args.action == "integrity":
        print(json.dumps(call("integrity"), indent=2))
        return
    if args.action == "metrics":
        print(json.dumps(call("metrics", ref={"metric":"history"}), indent=2))
        return
    status = call("status")
    if args.action == "status":
        status["tickets"] = {k[:12]: v for k, v in status["tickets"].items()}
        print(json.dumps(status, indent=2))
    elif args.action in ("enroll", "invite"):
        from getpass import getpass

        if not args.member or args.code:
            p.error(
                "Specify only the Swarm name. Enter the address at the hidden prompt."
            )
        email = getpass("Invited email (hidden): ")
        if (
            args.action == "invite"
            and input(f"Send private instructions to {args.member}? Type SEND: ")
            != "SEND"
        ):
            raise SystemExit("Canceled")
        result = call(args.action, args.member, email)
        print(result)
        if result.get("state") == "unknown":
            raise SystemExit("Stop. Check provider history before any further mail.")
    elif args.action == "pair":
        matches = [k for k in status["tickets"] if k[:12] == args.code]
        if len(matches) != 1:
            raise SystemExit("No unique pending code")
        print(call("pair", args.member, matches[0]))
    else:
        print(call("disable", args.member))


if __name__ == "__main__":
    main()
