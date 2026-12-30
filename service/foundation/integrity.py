"""Service integrity independent of Render liveness. Never log member or research data."""

import asyncio
import logging
import time
from contextlib import closing
from pathlib import Path

from starlette.responses import PlainTextResponse

from foundation import metrics, recovery, search
from swarm.commons import require

log = logging.getLogger(__name__)
CHECK_SECONDS = 60
GRACE = 2 * CHECK_SECONDS


def hold_path(journal):
    return Path(str(journal) + ".hold")


def held(journal):
    if not journal:
        return False
    try:
        hold_path(journal).lstat()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


class Containment:
    """Operator-controlled persistent disk marker. No public activation route."""

    def __init__(self, app, journal):
        self.app = app
        self.journal = journal

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and held(self.journal):
            if scope["path"] == "/health":
                return await PlainTextResponse("maintenance")(scope, receive, send)
            return await PlainTextResponse("Unavailable", status_code=503)(
                scope, receive, send
            )
        return await self.app(scope, receive, send)


def journal_receipts(db):
    """Check the independent chain and replay only receipt state across the reset."""
    receipts = {}

    def capture(changes):
        for kind, i, value, remove in changes:
            if kind == "foundation":
                receipts.clear()
            if kind == "receipt":
                if remove:
                    receipts.pop(i, None)
                else:
                    receipts[i] = value

    with closing(recovery.connect(db.store.journal)) as con:
        recovery.verify(db, con, db.prior, False, observe=capture)
    return receipts


def reconcile(db, at, *, full=False):
    db.verify_head()
    receipts = db.all("receipt")
    if full and db.store.journal:
        require(journal_receipts(db) == receipts, "Receipt ledger mismatch")
    published = db.all("public")
    visible = {
        r["id"]: r for r in receipts.values() if r["visible"] and r.get("license")
    }
    require(
        len(visible)
        == sum(1 for r in receipts.values() if r["visible"] and r.get("license"))
        and visible.keys() == published.keys(),
        "Receipt mismatch",
    )
    projected = {
        i: db.decode("note", i, data)
        for i, data in db.run(
            "SELECT n.id,n.data FROM private_beta n JOIN private_beta p ON p.id=n.id "
            "WHERE n.kind='note' AND p.kind='public'"
        )
    }
    require(
        projected == published
        and all(n["by"] == visible[i]["member"] for i, n in projected.items()),
        "Projection mismatch",
    )
    indexed = {
        (i, bytes(term))
        for i, term in db.run(
            "SELECT r.id,s.term FROM private_beta r JOIN swarm_terms s ON s.seq=r.seq "
            "WHERE r.kind='receipt'"
        )
    }
    require(
        all(
            (i, search.tag(db, "receipts:" + r["member"])) in indexed
            for i, r in receipts.items()
        ),
        "Receipt index mismatch",
    )
    if db.get("foundation", "day-zero"):
        metrics.read_facts(db, at)
        if full:
            db.record()
    version = metrics.VERSION
    opened = db.get("metric_day", version + "/opening")
    through = db.get("metrics_meta", "through/" + version)
    problems = []
    if not opened or not through:
        problems.append("opening_missing")
    else:
        due = (at - GRACE) // metrics.DAY * metrics.DAY
        if through < due:
            problems.append("close_overdue")
        if through > metrics.midnight(opened["start"][:10]) + metrics.DAY - 1:
            date = metrics.iso(through - 1)[:10]
            ident = version + "/" + date
            row = db.get("metric_day", ident)
            public = db.get("metric_series", ident)
            if (
                not row
                or not public
                or row["end_exclusive"] != metrics.iso(through)
                or row["revision"] != public["revision"]
                or row["public"]["current"]["records_total"] != public["records_total"]
            ):
                problems.append("close_incomplete")
    return problems


class Monitor:
    def __init__(self, store):
        self.store = store
        self.last = None
        self.last_full = None
        self.issues = ["pending"]

    def status(self, at=None):
        at = int(time.time()) if at is None else at
        issues = list(self.issues)
        if held(self.store.journal):
            issues.append("maintenance")
        if self.last is None or at - self.last > GRACE:
            issues.append("check_overdue")
        return {
            "ok": not issues,
            "checked_at": metrics.iso(self.last) if self.last else None,
            "reconciled_at": metrics.iso(self.last_full) if self.last_full else None,
            "issues": issues,
        }

    def check(self, at=None):
        at = int(time.time()) if at is None else at
        full = self.last_full is None or at - self.last_full >= 3600
        try:
            with self.store.tx() as db:
                issues = reconcile(db, at, full=full)
            if full:
                self.last_full = at
        except Exception:  # noqa: BLE001 - alarm even if decoding failed, without disclosing data
            issues = ["record_or_journal_mismatch"]
        if issues:
            log.error("Swarm integrity alarm: %s", ",".join(issues))
        elif self.issues and self.issues != ["pending"]:
            log.warning("Swarm integrity restored")
        self.issues = issues
        self.last = at
        return self.status(at)

    async def run(self):
        while True:
            await asyncio.to_thread(self.check)
            await asyncio.sleep(CHECK_SECONDS)
