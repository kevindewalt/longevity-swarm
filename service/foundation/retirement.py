"""Archive and retire the legacy reading records. Receipts are read-only here."""
from collections import Counter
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


def original_digest(edition, original, invitations):
    counts = {k: sum(row[1] == k for row in original) for k in STALE}
    counts.update(legacy_invitations=len(invitations))
    digest = key([FLAG, edition, counts, invitations,
                  [hashlib.sha256(r[3]).hexdigest() for r in original]])
    return counts, digest


def review(db, request):
    if db.get("metrics_meta", FLAG):
        return dict(state="complete", archived=len(rows(db, True)), remaining=len(rows(db)))
    original = rows(db)
    invitations = {i: r for i, r in db.all("invitation").items() if r.get("test") is True}
    counts, digest = original_digest(db.head()["edition"], original, invitations)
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


ERASED = "erased-reading-v1"
EXPECTED = {"prior/seen": 4, "prior/marker": 1, "owner_letter": 1}


def prior_receipts(db):
    """Classify every old receipt against the record at reset. Return no identities or text."""
    from foundation import baseline

    def previous(kind, ident):
        if not isinstance(ident, str) or not ident:
            return None
        result = db.run("SELECT data FROM private_beta WHERE kind=? AND id=?",
                        ("prior/" + kind, ident)).fetchone()
        return db.decode(kind, ident, result[0]) if result else None

    counts = Counter()
    evidence = Counter()
    fingerprints = []
    for ident, blob in db.run("SELECT id,data FROM private_beta WHERE kind='prior/receipt' ORDER BY seq"):
        receipt = db.decode("receipt", ident, blob)
        fingerprints.append(hashlib.sha256(bytes(blob)).hexdigest())
        target = receipt.get("id")
        note = previous("note", target)
        public = previous("public", target)
        visible = receipt.get("visible")
        decision = receipt.get("decision")
        if visible is True and decision in ("share", "submit") and note and note.get("by") == receipt.get("member"):
            if public == note and target in baseline.BASE["previous"]:
                group = "public_at_reset"
            elif public is None:
                group = "earlier_member_post"
            else:
                group = "check_publication"
        elif visible is False and decision == "decline":
            group = "declined_with_matching_post" if note or public else "declined"
        else:
            group = "unclassified"
        counts[group] += 1
        event_id = receipt.get("terms_event")
        if event_id:
            event = db.get("joined", event_id)
            matched = (event and event_id == "terms/" + key(event)
                       and event.get("member") == receipt.get("member")
                       and event.get("app") == receipt.get("app")
                       and event.get("version") == receipt.get("terms_version"))
            evidence[group + ("_matched_terms" if matched else "_check_terms")] += 1
        if receipt.get("license"):
            evidence[group + "_with_license"] += 1
        if group == "declined" and not target and not (set(receipt) - {
                "member", "app", "decision", "visible", "at"}):
            evidence["declined_metadata_only"] += 1
    return dict(total=len(fingerprints), outcomes=dict(counts), evidence=dict(evidence),
                digest=key(fingerprints))


def inventory(db):
    require(db.get("metrics_meta", FLAG) is True, "No completed archive.")
    archived = rows(db, archive=True)
    # Reconstruct the exact old preview for comparison with the off-host record.
    invitations = {}
    for ident, item in db.all("invitation").items():
        if item.get("owner_only") is True:
            invitations[ident] = dict(item, test=True)
            del invitations[ident]["owner_only"]
    counts, original = original_digest(db.head()["edition"], archived, invitations)
    del counts["legacy_invitations"]
    report = dict(archived=counts, remaining=len(rows(db)), receipts=prior_receipts(db),
                  erased=db.get("metrics_meta", ERASED) is True)
    if not report["erased"]:
        report["original_digest"] = original
        report["digest"] = key([ERASED, original, report, [
            [seq, kind, ident, until] for seq, kind, ident, _, until in archived]])
    return report


def clear_archive(db, *, replay=False):
    """The v1 archive is frozen. Replayed backups can lack transient checks."""
    require(db.get("metrics_meta", FLAG) is True and not rows(db), "Archive not isolated.")
    archived = rows(db, archive=True)
    counts = Counter(row[1] for row in archived)
    if replay:
        require(all(counts[k] <= n for k, n in EXPECTED.items()), "Unexpected archive on restore.")
    else:
        require(counts == EXPECTED, "Unexpected archive inventory.")
    for seq, kind, ident, blob, _ in archived:
        deleted = db.run("DELETE FROM swarm_retired_v1 WHERE seq=? AND kind=? AND id=? AND data=?",
                         (seq, kind, ident, blob))
        require(deleted.rowcount == 1, "Archive changed during cleanup.")
    require(not rows(db, archive=True), "Archive cleanup incomplete.")


def erase(db, request):
    """Only the reviewed, fixed six rows. The journal records completion, never row contents."""
    before = inventory(db)
    require(isinstance(request, dict) and not before["erased"]
            and before["archived"] == EXPECTED and before["remaining"] == 0
            and request.get("digest") == before["digest"], "Review archive again.")
    require(before["receipts"]["total"] == 11, "Earlier receipts changed.")
    saved = request["checkpoint"]
    latest = recovery.checkpoint(db, saved)
    require(latest["tip"] == saved["tip"] and latest["edition"] == saved["edition"],
            "Update the independent checkpoint.")
    db.verify_head()
    clear_archive(db)
    db.put("metrics_meta", ERASED, True)
    after = inventory(db)
    require(after["receipts"] == before["receipts"] and after["erased"], "Receipt check failed.")
    return after
