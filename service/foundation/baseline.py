"""Day zero for the shared collection. Only previously public work can cross over."""
import json
import time
from pathlib import Path

from swarm.commons import key, require

BASE = json.loads(Path(__file__).with_name("open-data.json").read_text(encoding="utf-8"))
require(key(BASE) == "963d61e349754a0c22608212cfcb655136e96269d2dfa3c416cd6e36008e62a3",
        "Unexpected starting collection")
OLD = "b460419c42dcd210daf845f0cba6897952c158cd59580cea5d1b1ebc1ce1d6a7"
OLD_CONTEXT = "7d14e2a4136bf43589469c28d894cea3beec38f716a1151b3e71272b477ca702"
CREDIT = "Foundational Swarm Data"
REFERENCES = frozenset(BASE["reference_ids"])
PREFIX = {i[:12]: i for i in BASE["previous"]}
START = dict(credit=CREDIT, records=len(BASE["notes"]), edition=BASE["edition"],
             library_references=len(REFERENCES), questions=sum("question" in n for n in BASE["notes"].values()))
START["research_notes"] = START["records"] - START["library_references"] - START["questions"]


def canonical(prefix):
    old = PREFIX.get(prefix[:12])
    return BASE["previous"][old] if old and old.startswith(prefix) else prefix


def rotate(db, marker):
    """The journal replays this boundary followed by the actual notes and context."""
    db.verify_head()
    require(not db.get("foundation", "day-zero") and marker["edition"] == BASE["edition"]
            and db.head()["edition"] == OLD and key(db.all("context")) == OLD_CONTEXT,
            "Collection changed since review")
    public = db.all("public")
    require(len(public) == 2 and all(i in BASE["previous"] and key(n) == i for i,n in public.items()),
            "Public donations changed since review")
    # Authenticated ciphertext retains its original kind. No archive row can
    # match a participant query. The original journal and account state survive.
    db.run("UPDATE private_beta SET kind='prior/' || kind WHERE kind IN "
           "('note','context','public','receipt','marker','release','seen','visit','library_part')")
    db.run("DELETE FROM swarm_terms" if db.store.local else "TRUNCATE TABLE swarm_terms")
    db.put("foundation", "day-zero", marker)
    db.put("meta", "seed", BASE["edition"])
    db.changed = db.public_changed = True


def install(db):
    from foundation import search
    marker = db.get("foundation", "day-zero")
    if marker:
        require(marker["edition"] == BASE["edition"], "Unexpected generation")
        return
    require(db.changes is not None, "Recovery log required")
    require(not db.all("draft"), "Unfinished review in progress")
    rotate(db, dict(START, at=int(time.time())))
    db.append_batch(BASE["notes"].values())
    search.apply_context(db, BASE["context"])
    db.verify_head()
    require(db.head()["edition"] == BASE["edition"] and db.all("context") == BASE["context"],
            "Incomplete starting collection")
