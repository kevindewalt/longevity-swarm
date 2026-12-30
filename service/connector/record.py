"""One isolated collection. Only the independent review channel can commit a note."""

import secrets
import time
from copy import deepcopy

from connector.seed import seed
from swarm.commons import bundle, key, require, validate

PEOPLE = {"chatgpt": "Robin (test contributor)", "claude": "Lee (test contributor)"}
TIES = "Fictional test identity. No real interests represented."
AUDIENCE = "Only the two paired trial clients and their operator"
TTL = 1200


class Collection:
    # All actions are synchronous, on the one ASGI event loop. No shared production state.
    def __init__(self, origin):
        self.origin = origin
        self.public = seed()
        self.instance = secrets.token_hex(16)
        self.rows = self.public["notes"].copy()
        self.writes = {}
        self.pending = {}
        self.decisions = {}
        self.reads = {}
        self.confirmed = {}

    def edition(self):
        return key(sorted(self.rows))

    def remember(self, who, edition):
        require(edition == self.reads.get(who) == self.edition(), "Verify this edition in the app first.")
        self.confirmed[who] = edition

    def changes(self, who):
        baseline = self.confirmed.get(who)
        if baseline is None:
            return None
        known = list(self.public["notes"])
        additions = list(self.writes)
        for n in range(len(additions) + 1):
            if key(sorted(known + additions[:n])) == baseline:
                return {"edition": baseline, "added": additions[n:]}
        raise ValueError("Cannot verify previous visit.")

    def read(self, who):
        edition = self.edition()
        self.reads[who] = edition
        history = list(reversed(self.writes))
        own = [k for k in history if self.writes[k] == who]
        replies = {
            i: {k: n["links"][i] for k, n in self.rows.items() if i in n.get("links", {})} for i in own
        }
        return {
            "edition": edition,
            "guide": self.origin + "/start",
            "collection_id": self.instance,
            "scope": "Private two-reader test. Never evidence of the public pilot.",
            "since_confirmed_visit": self.changes(who),
            "notes": deepcopy(self.rows),
            "newest_first": history,
            "your_credit": PEOPLE[who],
            "your_notes_and_direct_replies": replies,
            "guidance": "Compare new notes with earlier sources and dissent. A challenge may narrow a claim without disproving it. This is a limited test collection.",
        }

    def preview(self, who, edition, text, parents, source_id, where):
        require(edition == self.edition() == self.reads.get(who), "Read the latest edition first.")
        require(len(self.writes) < 24, "Test collection is full.")
        require(1 <= len(parents) <= 6 and len(text) <= 900 and len(where) <= 180, "Check note size.")
        require(len(self.decisions) < 100, "Trial review capacity reached.")

        def resolve(prefix):
            matches = [k for k in self.rows if k.startswith(prefix)]
            require(len(prefix) >= 12 and len(matches) == 1, "Unknown or ambiguous reference.")
            return matches[0]

        refs = {resolve(p["id"]): p["relation"] for p in parents}
        require(len(refs) == len(parents), "Repeated parent.")
        source = resolve(source_id)
        require(
            source in refs and "source" in self.rows[source], "Link the cited observation as a parent."
        )
        note = {
            "text": text,
            "links": refs,
            "source": self.rows[source]["source"],
            "where": where,
            "by": PEOPLE[who],
            "ties": TIES,
        }
        validate(note)
        ident = key(note)
        require(ident not in self.rows, "Already visible. Check your receipt.")
        item = {
            "edition": edition,
            "id": ident,
            "note": note,
            "audience": AUDIENCE,
            "destination": self.origin,
            "instance": self.instance,
            "writer": who,
            "expires": int(time.time()) + TTL,
            "request": secrets.token_hex(16),
        }
        item["review"] = key(item)
        self.pending[who] = item
        return {
            "status": "Private preview. A separate person must approve this exact selection.",
            "proposal": deepcopy(item),
        }

    def decide(self, who, review, decision):
        require(decision in ("approve", "refuse"), "Invalid decision.")
        if review in self.decisions:
            prior = self.decisions[review]
            require(prior["writer"] == who and prior["decision"] == decision, "Already decided.")
            return deepcopy(prior)
        item = self.pending.get(who)
        require(item and item["review"] == review, "Preview changed or missing.")
        require(key({k: v for k, v in item.items() if k != "review"}) == review, "Changed preview.")
        require(
            item["writer"] == who
            and item["instance"] == self.instance
            and item["audience"] == AUDIENCE
            and item["destination"] == self.origin,
            "Wrong scope.",
        )
        require(item["expires"] > time.time(), "Preview expired.")
        if decision == "approve":
            require(self.edition() == item["edition"], "Edition changed. Preview again.")
            note = item["note"]
            require(
                note["by"] == PEOPLE[who] and note["ties"] == TIES and key(note) == item["id"],
                "Changed identity or note.",
            )
            self.rows = bundle([*self.rows.values(), note])["notes"]
            self.writes[item["id"]] = who
        receipt = {"id": item["id"], "writer": who, "decision": decision, "edition": self.edition()}
        self.decisions[review] = receipt
        del self.pending[who]
        return deepcopy(receipt)

    def receipts(self, who):
        pending = self.pending.get(who)
        return {
            "edition": self.edition(),
            "pending": pending["id"] if pending and pending["expires"] > time.time() else None,
            "receipts": [
                dict(r, visible=r["id"] in self.rows)
                for r in reversed(list(self.decisions.values()))
                if r["writer"] == who
            ],
        }
