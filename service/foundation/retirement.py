"""Move obsolete operational rows to an encrypted, reversible archive. No account changes."""
import hashlib

from foundation import recovery
from swarm.commons import key, require

FLAG = "archived-reading-v1"
STALE = ("prior/seen", "prior/marker", "owner_letter")
COLUMNS = "seq,kind,id,data,until_at"
FILTER = "kind IN (?,?,?)"


def rows(db, archive=False):
    table = "swarm_retired_v1" if archive else "private_beta"
    return [(n, k, i, bytes(blob), until) for n, k, i, blob, until in db.run(
        f"SELECT {COLUMNS} FROM {table} WHERE {FILTER} ORDER BY seq", STALE)]


def restore_archive(db):
    """Restore original ciphertext and row positions. Any collision aborts the transaction."""
    db.run(f"INSERT INTO private_beta({COLUMNS}) SELECT {COLUMNS} FROM swarm_retired_v1 "
           f"WHERE {FILTER}", STALE)
    require(rows(db) == rows(db, True), "Archive restore mismatch")


def archive(db):
    original = rows(db)
    db.run("CREATE TABLE IF NOT EXISTS swarm_retired_v1(seq BIGINT PRIMARY KEY, "
           "kind TEXT NOT NULL, id TEXT NOT NULL, data BYTEA NOT NULL, until_at BIGINT, UNIQUE(kind,id))")
    db.run(f"INSERT INTO swarm_retired_v1({COLUMNS}) SELECT {COLUMNS} FROM private_beta "
           f"WHERE {FILTER}", STALE)
    require(rows(db, True) == original, "Archive mismatch")
    # The encrypted originals stay in this database. Prove that every row can
    # be put back before committing the move. No access or research kinds.
    db.run(f"DELETE FROM private_beta WHERE {FILTER}", STALE)
    db.run("SAVEPOINT prove_restore")
    restore_archive(db)
    require(rows(db) == original, "Original rows changed")
    db.run("ROLLBACK TO SAVEPOINT prove_restore")
    db.run("RELEASE SAVEPOINT prove_restore")
    require(not rows(db) and rows(db, True) == original, "Archive move mismatch")


def review(db, request):
    if db.get("metrics_meta", FLAG):
        return dict(state="complete", archived=len(rows(db, True)), remaining=len(rows(db)))
    original = rows(db)
    counts = {k: sum(row[1] == k for row in original) for k in STALE}
    invitations = {i: r for i, r in db.all("invitation").items() if r.get("test") is True}
    counts.update(legacy_invitations=len(invitations))
    digest = key([FLAG, db.head()["edition"], counts, invitations,
                  [hashlib.sha256(r[3]).hexdigest() for r in original]])
    if request is None:
        return dict(state="preview", counts=counts, digest=digest)
    require(request["digest"] == digest, "Review archive again")
    recovery.verify_checkpoint(db.store.journal, request["checkpoint"])
    db.verify_head()
    archive(db)
    for ident, row in invitations.items():
        del row["test"]
        db.put("invitation", ident, dict(row, owner_only=True))
    db.put("metrics_meta", FLAG, True)
    return dict(state="complete", counts=counts, archived=len(rows(db, True)))
