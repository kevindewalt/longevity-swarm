"""Operator tools. No network listeners, credential output, automatic cutover or release."""

import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path

import httpx
from psycopg.conninfo import conninfo_to_dict

from foundation import integrity
from foundation.store import Store
from swarm.commons import require


def probe(origin, *, fetch=httpx.get, at=None):
    """Outside-in signal. The response must be a fresh, affirmative result."""
    response = fetch(origin.rstrip("/") + "/integrity", timeout=15)
    response.raise_for_status()
    data = response.json()
    now = int(time.time()) if at is None else at
    checked = int(datetime.fromisoformat(data["checked_at"]).timestamp())
    require(data["ok"] is True and 0 <= now - checked <= integrity.GRACE, "Stale check")
    return data["checked_at"]


def contain(journal):
    require(
        journal.is_absolute() and journal.is_file() and not journal.is_symlink(),
        "Missing journal",
    )
    integrity.hold_path(journal).touch(mode=0o600, exist_ok=True)


def recover(origin, target, material, journal, expected, original, checkpoint=None):
    require(target and target != original, "Use a separate recovery database")
    if isinstance(target, Path):
        require(
            target.is_file() and not target.samefile(original), "Use an isolated copy"
        )
    else:
        left, right = (conninfo_to_dict(v) for v in (original, target))
        require(
            left.get("host")
            and right.get("host")
            and (left["host"], left.get("dbname"))
            != (right["host"], right.get("dbname")),
            "Check database host and name",
        )
    require(
        journal.is_absolute() and journal.is_file() and not journal.is_symlink(),
        "Use an isolated copy of the journal",
    )
    require(integrity.held(journal), "Contain the copy first")
    if checkpoint is not None:
        from foundation.recovery import verify_checkpoint
        verify_checkpoint(journal, checkpoint)
    store = Store(
        origin,
        target,
        material,
        journal=journal,
        maintenance="restore",
        expected=expected,
    )
    with store.tx() as db:
        for kind in (
            "grant",
            "browser",
            "ticket",
            "client",
            "draft",
            "visit",
            "challenge",
        ):
            require(not db.all(kind), "Old access or private draft survived")
        db.record()
        issues = integrity.reconcile(db, int(time.time()), full=True)
        result = {
            "edition": db.head()["edition"],
            "records": db.head()["count"],
            "receipts": len(db.all("receipt")),
            "public_donations": len(db.all("public")),
            "issues": issues,
            "contained": True,
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["probe", "hold", "restore-copy"])
    parser.add_argument("--expected")
    parser.add_argument("--checkpoint", type=Path)
    args = parser.parse_args()
    if args.action == "probe":
        try:
            print("Verified", probe("https://mcp.longevityswarm.com"))
        except Exception:  # noqa: BLE001 - never print endpoint errors or credentials
            raise SystemExit(
                "Swarm integrity alarm. Check the operator incident card."
            ) from None
        return
    journal = Path(os.environ["BETA_RECOVERY_LOG"])
    if args.action == "hold":
        contain(journal)
        print("Hold placed. Verify access from outside.")
        return
    copy = Path(os.environ["SWARM_RECOVERY_COPY"])
    require(
        args.expected and not copy.samefile(journal),
        "Separate journal and expected edition required",
    )
    require(
        os.environ.get("SWARM_ISOLATED_TARGET") == "confirmed",
        "Confirm the isolated database first",
    )
    contain(copy)
    result = recover(
        os.environ["RENDER_EXTERNAL_URL"].rstrip("/"),
        os.environ["SWARM_RECOVERY_DATABASE_URL"],
        os.environ["BETA_STATE_KEY"],
        copy,
        args.expected,
        os.environ["BETA_DATABASE_URL"],
        json.loads(args.checkpoint.read_text()) if args.checkpoint else None,
    )
    print(json.dumps(result))
    if result["issues"]:
        raise SystemExit("Keep isolated. Check saved metrics.")


if __name__ == "__main__":
    main()
