"""Connect actions carry a versioned notice. Refresh never creates consent."""
from pathlib import Path
from hashlib import sha256

from swarm.commons import key, require
from foundation.auth import now

TERMS = Path(__file__).with_name("terms.html").read_text(encoding="utf-8")
VERSION = "1.3"
DIGEST = sha256(TERMS.encode()).hexdigest()
# Removing browser drafts changes neither the license nor authority to publish.
# Preserve the actual version 1 event, never record agreement by inference. Pin all
# texts so this exception cannot silently apply to another revision.
V1 = "916ab4d80dd7d70e56bb5921b0216e126792cf5c156d70d96292d17bd8e94c72"
CLARIFICATION = "663ef45ce6f4592f72d9d6bdc11779054e63075e31dad1a48853aeba1582468a"
CHAT_REVIEW = "c79c69b6228a73334c1eb4f589ee3bea1637659eda58dcda290313caf092054e"
# Removing old bookmark links does not change the terms of publication.
CHAT_VISITS = "32955005f9780a76de565fc3658bfe985827b882efdb3bc12426ca0c6e86b8bb"
FIELD = f'<input type="hidden" name="terms" value="{DIGEST}">'
AUDIENCE = "Public, including anyone who downloads the data"
RECONNECT = ("Reading is still available. Before donating, open the existing Swarm connection "
             "in your app and connect with the same email to review the current Terms of Service. "
             "Do not restart or expand an earlier automatic task.")


def accept(db, member, app, action):
    event = dict(member=member, app=app, action=action, at=now(), version=VERSION, digest=DIGEST)
    ident = "terms/" + key(event)
    db.put("joined", ident, event)
    return ident


def accepted_event(db, actor):
    ident = actor.get("terms", "")
    event = db.get("joined", ident) if isinstance(ident,str) and ident.startswith("terms/") else None
    if (not event or event.get("member") != actor["member"] or event.get("app") != actor["app"]
            or ident != "terms/" + key(event)):
        return None
    accepted = (event.get("version"), event.get("digest"))
    if accepted == (VERSION, DIGEST):
        return event
    if (VERSION, DIGEST) == ("1.3", CHAT_VISITS) and accepted in {
            ("1", V1), ("1.1", CLARIFICATION), ("1.2", CHAT_REVIEW)}:
        return event
    return None


def current(db, actor):
    return accepted_event(db, actor) is not None


def publish(db, note, actor):
    event = accepted_event(db, actor)
    require(event is not None, RECONNECT)
    require(note["by"] == actor["member"], "Unexpected contributor")
    # Only an authorized, committed donation enters this projection. Never scan
    # member notes, account records, drafts or earlier receipts for public data.
    fields = (("question", "links", "by", "ties") if "question" in note else
              ("text", "links", "by", "source", "where", "ties"))
    db.put("public", key(note), {k: note[k] for k in fields if k in note})
    return {"terms_version": event["version"], "terms_event": actor["terms"], "license": "CC-BY-4.0"}
