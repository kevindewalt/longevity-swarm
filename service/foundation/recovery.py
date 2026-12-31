"""Independent encrypted redo log for one beta writer. Never create it at server startup."""
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

from swarm.commons import require

DURABLE = frozenset("feedback metric_day metric_revision metric_series metrics_meta census foundation note context receipt public member mailbox disabled joined invitation marker release".split())
# These must never be copied into the redo log. A rollback invalidates them all.
TRANSIENT = frozenset("grant code ticket client browser invitation_link active_link selection challenge cooldown draft visit seen disconnect library_part".split())
BARRIER = frozenset("grant browser invitation_link active_link challenge cooldown code ticket draft client selection".split())
STOP = "Recovery required. Keep the service closed and verify the independent log."


def record(db, kind, ident, value=None, *, remove=False):
    if db.changes is None:
        return
    if kind in DURABLE:
        db.changes.append([kind, ident, value, remove])
    elif kind in BARRIER:
        db.access_changed = True


def connect(path):
    require(path.is_absolute() and path.is_file() and not path.is_symlink(), STOP)
    con = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5)
    con.execute("PRAGMA synchronous=FULL")
    return con


def encode(db, last, changes):
    entry = [db.store.origin, last, secrets.token_hex(16), db.head()["edition"], changes]
    payload = db.store.box.encrypt(json.dumps(entry, separators=(",", ":")).encode())
    return hashlib.sha256(payload).hexdigest(), payload


def initialize(db):
    path = db.store.journal
    require(path.is_absolute() and db.get("meta", "recovery") is None, STOP)
    # Exclusive creation. An existing backup must never be replaced.
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    with closing(connect(path)) as con, con:
        con.execute("CREATE TABLE ledger(n INTEGER PRIMARY KEY, body BLOB NOT NULL, confirmed INTEGER NOT NULL)")
        con.execute("CREATE TABLE watermark(singleton INTEGER PRIMARY KEY CHECK(singleton=1), tip TEXT NOT NULL)")
        tip, payload = encode(db, None, [])
        con.execute("INSERT INTO watermark VALUES(1,?)", (tip,))
        con.execute("INSERT INTO ledger VALUES(1,?,0)", (payload,))
        db.initial = (1, tip)
        db.put("meta", "recovery", tip)


def replay(db, changes):
    for kind, ident, value, remove in changes:
        require(kind in DURABLE, STOP)
        if kind == "foundation":
            from foundation import baseline
            require(ident == "day-zero" and not remove, STOP)
            baseline.rotate(db, value)
            continue
        if remove:
            db.drop(kind, ident)
            if kind == "context":
                db.put("meta", "index", "rebuild-after-recovery")
        else:
            if kind == "metrics_meta" and ident == "archived-reading-v1" and value is True:
                from foundation import retirement
                retirement.archive(db)
            if kind == "metrics_meta" and ident == "erased-reading-v1" and value is True:
                from foundation import retirement
                retirement.clear_archive(db, replay=True)
            if kind == "marker":
                # Physical sequence numbers differ after replay. Rebuild from the logical prefix.
                value.pop("seq", None)
            db.put(kind, ident, value)
            if kind == "context":
                db.put("meta", "curated", True)
                db.put("meta", "index", "rebuild-after-recovery")


def verify(db, con, marker, restore, *, observe=None):
    expected_tip = con.execute("SELECT tip FROM watermark WHERE singleton=1").fetchone()
    previous = None
    found = False
    for number, (n, body, confirmed) in enumerate(con.execute(
            "SELECT n,body,confirmed FROM ledger ORDER BY n"), 1):
        require(n == number and confirmed, STOP)
        origin, prior, _, edition, changes = json.loads(db.store.box.decrypt(body))
        require(origin == db.store.origin and prior == previous, STOP)
        previous = hashlib.sha256(body).hexdigest()
        if observe is not None:
            observe(changes)
        if found:
            require(restore, STOP)
            replay(db, changes)
        if previous == marker:
            found = True
        if found:
            require(db.head()["edition"] == edition, STOP)
    require(found and expected_tip == (previous,), STOP)
    if restore:
        # Re-authenticate everyone. No old client, grant, draft, code or invitation survives.
        for kind in TRANSIENT:
            db.run("DELETE FROM private_beta WHERE kind=?", (kind,))
        db.put("meta", "recovery", previous)
        db.verify_head()
    return previous


def settle(db, con, marker):
    """Only against the intact, isolated original writer, never an older restore."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        n, body, confirmed = con.execute("SELECT n,body,confirmed FROM ledger ORDER BY n DESC LIMIT 1").fetchone()
        tip = hashlib.sha256(body).hexdigest()
        origin, prior, _, edition, _ = json.loads(db.store.box.decrypt(body))
        require(not confirmed and origin == db.store.origin, STOP)
        require(con.execute("SELECT tip FROM watermark WHERE singleton=1").fetchone() == (tip,), STOP)
        if marker == tip:
            require(db.head()["edition"] == edition, STOP)
            con.execute("UPDATE ledger SET confirmed=1 WHERE n=?", (n,))
        else:
            # A rolled-back transaction returned no acknowledgement. Preserve its
            # encrypted payload for incident review, never replay it as a write.
            require(n > 1 and marker == prior, STOP)
            con.execute("CREATE TABLE IF NOT EXISTS interrupted(body BLOB NOT NULL)")
            con.execute("INSERT INTO interrupted VALUES(?)", (body,))
            con.execute("DELETE FROM ledger WHERE n=?", (n,))
            con.execute("UPDATE watermark SET tip=?", (prior,))
        verify(db, con, marker, False)


def begin(db, init, mode):
    marker = db.get("meta", "recovery")
    path = db.store.journal
    if path is None:
        require(marker is None and not mode, STOP)
        return
    if mode == "enable":
        initialize(db)
        return
    require(marker, STOP)
    with closing(connect(path)) as con:
        if mode == "settle-original":
            settle(db, con, marker)
        if init:
            marker = verify(db, con, marker, mode == "restore")
        last = con.execute("SELECT body,confirmed FROM ledger ORDER BY n DESC LIMIT 1").fetchone()
        require(con.execute("SELECT tip FROM watermark WHERE singleton=1").fetchone() == (marker,), STOP)
        require(last and last[1] and hashlib.sha256(last[0]).hexdigest() == marker, STOP)
    db.prior = marker
    db.changes = []
    # A second rollback to the exact same point must still invalidate sessions.
    db.access_changed = mode == "restore"


def stage(db):
    if getattr(db, "initial", None):
        return db.initial
    if db.changes is None or not (db.changes or db.access_changed):
        return None
    tip, payload = encode(db, db.prior, db.changes)
    with closing(connect(db.store.journal)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        n, last, confirmed = con.execute("SELECT n,body,confirmed FROM ledger ORDER BY n DESC LIMIT 1").fetchone()
        require(confirmed and hashlib.sha256(last).hexdigest() == db.prior, STOP)
        require(con.execute("UPDATE watermark SET tip=? WHERE singleton=1 AND tip=?", (tip, db.prior)).rowcount == 1, STOP)
        con.execute("INSERT INTO ledger VALUES(?,?,0)", (n+1, payload))
    db.put("meta", "recovery", tip)
    return n+1, tip


def confirm(path, pending):
    n, tip = pending
    with closing(connect(path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        last, payload = con.execute("SELECT n,body FROM ledger ORDER BY n DESC LIMIT 1").fetchone()
        require(last == n and hashlib.sha256(payload).hexdigest() == tip, STOP)
        require(con.execute("UPDATE ledger SET confirmed=1 WHERE n=? AND confirmed=0", (n,)).rowcount == 1, STOP)


if __name__ == "__main__":
    import argparse
    from foundation.store import Store
    cli = argparse.ArgumentParser(description="Offline only. Stop the writer and isolate the target first.")
    cli.add_argument("action", choices=("enable", "restore", "settle-original"))
    cli.add_argument("--expect-edition", required=True)
    args = cli.parse_args()
    Store(os.environ["RENDER_EXTERNAL_URL"].rstrip("/"), os.environ["BETA_DATABASE_URL"],
          os.environ["BETA_STATE_KEY"], journal=Path(os.environ["BETA_RECOVERY_LOG"]),
          maintenance=args.action, expected=args.expect_edition)
    print("Local operation complete. Keep isolated for independent verification.")


def verify_checkpoint(path, saved):
    """An independent witness can rule out an older, internally consistent copy."""
    with closing(connect(path)) as con:
        row = con.execute("SELECT body,confirmed FROM ledger WHERE n=?", (saved["position"],)).fetchone()
        require(row and row[1] and hashlib.sha256(row[0]).hexdigest() == saved["tip"],
                "Recovery copy does not contain the independent checkpoint")


def checkpoint(db, previous=None):
    import time
    path = db.store.journal
    require(path and db.prior, STOP)
    if previous:
        verify_checkpoint(path, previous)
    with closing(connect(path)) as con:
        n, body, confirmed = con.execute(
            "SELECT n,body,confirmed FROM ledger ORDER BY n DESC LIMIT 1"
        ).fetchone()
    require(confirmed and hashlib.sha256(body).hexdigest() == db.prior, STOP)
    return dict(position=n, tip=db.prior, edition=db.head()["edition"], at=int(time.time()))
