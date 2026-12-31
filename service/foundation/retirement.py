"""One reviewed retirement. Never delete research, credentials or evidence of consent."""
import json

from foundation import participation_stats, recovery
from swarm.commons import key, require

FLAG = "retired-reading-v1"
STALE = ("prior/seen", "prior/marker", "owner_letter")


def purge(db):
    for kind in STALE:
        db.run("DELETE FROM private_beta WHERE kind=?", (kind,))


def unclaimed(db):
    candidates = {name for name, value in db.all("disabled").items() if value is True
                  and not db.get("census", participation_stats.account(db, name))}
    # Check names wherever stored, including nested sign-in metadata and
    # older credits. A false match leaves the reservation in place.
    for kind in ("member", "mailbox", "invitation", "marker", "joined", "grant", "code",
                 "ticket", "release", "draft", "visit", "seen", "browser", "active_link",
                 "invitation_link", "selection", "challenge", "disconnect", "feedback",
                 "receipt", "prior/receipt", "prior/release", "prior/public", "public",
                 "prior/note", "note", "prior/context", "context"):
        if not candidates:
            break
        for ident, blob in db.run("SELECT id,data FROM private_beta WHERE kind=?", (kind,)):
            value = db.decode(kind.removeprefix("prior/"), ident, blob)
            text = (ident + " " + json.dumps(value, ensure_ascii=False)).casefold()
            candidates = {n for n in candidates if n.casefold() not in text}
    return sorted(candidates)


def review(db, request):
    if db.get("metrics_meta", FLAG):
        return {"state": "complete"}
    names = unclaimed(db)
    counts = {k: db.run("SELECT count(*) FROM private_beta WHERE kind=?", (k,)).fetchone()[0]
              for k in STALE}
    invitations = {i: r for i, r in db.all("invitation").items() if r.get("test") is True}
    protected = {r["client"] for k in ("grant", "ticket", "code") for r in db.all(k).values()}
    installed = {i for i, in db.run("SELECT id FROM private_beta WHERE kind='client' AND until_at IS NULL")}
    counts.update(reservations=len(names), retained_blocks=len(db.all("disabled")) - len(names),
                  app_registrations_without_grants_or_exchanges=len(installed - protected),
                  legacy_invitations=len(invitations))
    digest = key([db.head()["edition"], counts, names, invitations])
    if request is None:
        return dict(state="preview", counts=counts, digest=digest, reservations=names)
    require(request["digest"] == digest, "Review cleanup again")
    recovery.verify_checkpoint(db.store.journal, request["checkpoint"])
    db.verify_head()
    for name in names:
        db.drop("disabled", name)
    for ident, row in invitations.items():
        del row["test"]
        db.put("invitation", ident, dict(row, owner_only=True))
    purge(db)
    db.put("metrics_meta", FLAG, True)
    return dict(state="complete", counts=counts)
