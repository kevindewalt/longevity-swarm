"""Small private cohort. Encrypted rows, serialized transactions and immutable notes."""

import base64
import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from itertools import islice
from pathlib import Path

import psycopg
from cryptography.fernet import Fernet

from foundation.seed import seed
from swarm.commons import bundle, require, key, validate
from foundation import search, recovery, baseline
from foundation.domains import public_origin


# One host worker. Keep a second local request out of the gap between commits.
_WRITE_LOCK = threading.Lock()


class Store:
    def __init__(self, origin, dsn, secret, *, journal=None, maintenance=None, expected=None):
        require(maintenance in (None, "enable", "restore", "settle-original"), "Unknown maintenance operation")
        require(not maintenance or (journal and expected), "Missing recovery checks")
        self.public_generation = 0
        self.journal = journal
        require(len(secret) >= 32, "Missing storage key")
        # The original deployment identity anchors the encrypted store and
        # recovery journal. Only participant-facing URLs use the custom host.
        self.origin = origin
        self.public_origin = public_origin(origin)
        self.dsn = dsn
        self.local = isinstance(dsn, Path)
        self.post_key = hashlib.sha256(b"posting-v1:" + secret.encode()).digest()
        self.index_key = hashlib.sha256(b"search-v1:" + secret.encode()).digest()
        self.box = Fernet(
            base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
        )
        with self.tx(init=True, mode=maintenance, expected=expected) as db:
            # Expired rows were purged by tx. Preserve rotation and revocation
            # for still-active installations created before renewable grants.
            for ident, grant in db.all("grant").items():
                if "deadline" in grant:
                    del grant["deadline"]
                    db.put("grant", ident, grant)
            marker = db.get("meta", "origin")
            if marker is None:
                require(db.empty(), "Missing collection identity")
                db.put("meta", "origin", origin)
                db.put("meta", "seed", seed()["edition"])
            search.install(db)
            if marker is None:
                for ident, n in seed()["notes"].items():
                    db.put("note", ident, n)
            if db.get("foundation", "day-zero"):
                require(db.get("meta", "seed") == baseline.BASE["edition"], "Unexpected starting edition")
                db.record()
            else:
                require(db.get("meta", "seed") == seed()["edition"], "Seed migration needed")
                for i, n in seed()["notes"].items():
                    require(db.get("note", i) == n, "Incomplete seed")
            db.verify_head()

    @contextmanager
    def tx(self, init=False, mode=None, expected=None):
        if self.journal is None:
            with self._transaction(init, mode, expected) as db:
                yield db
        else:
            with _WRITE_LOCK, self._transaction(init, mode, expected) as db:
                yield db

    @contextmanager
    def _transaction(self, init, mode, expected):
        conn = (
            sqlite3.connect(self.dsn)
            if self.local
            else psycopg.connect(
                self.dsn,
                sslmode="require",
                connect_timeout=5,
                options="-c statement_timeout=5000",
            )
        )
        try:
            with conn:
                if self.local:
                    conn.execute("BEGIN IMMEDIATE")
                else:
                    conn.execute("SELECT pg_advisory_xact_lock(431072)")
                if init:
                    serial = (
                        "INTEGER PRIMARY KEY" if self.local else "BIGSERIAL PRIMARY KEY"
                    )
                    conn.execute(
                        f"CREATE TABLE IF NOT EXISTS private_beta(seq {serial}, kind TEXT NOT NULL, id TEXT NOT NULL, data BYTEA NOT NULL, until_at BIGINT, UNIQUE(kind,id))"
                    )
                db = Rows(self, conn)
                if not init or self.journal is not None:
                    require(db.get("meta", "origin") == self.origin, "Wrong store")
                if mode:
                    db.verify_head()
                    require(db.head()["edition"] == expected, "Unexpected recovery base")
                recovery.begin(db, init, mode)
                db.run(
                    "DELETE FROM private_beta WHERE until_at<=?", (int(time.time()),)
                )
                yield db
                if db.changed:
                    db.head()
                pending = recovery.stage(db)
            # No response can escape before both commits. Ambiguous outcomes stop service.
            if pending:
                recovery.confirm(self.journal, pending)
            if db.public_changed:
                self.public_generation += 1
        finally:
            conn.close()


class Rows:
    def __init__(self, store, conn):
        self.store = store
        self.conn = conn
        self.changed = False
        self.public_changed = False
        self.changes = None

    def head(self):
        return search.head(self)

    def verify_head(self):
        h = self.head()
        ids = [r[0] for r in self.run("SELECT id FROM private_beta WHERE kind='note' ORDER BY id")]
        require(h and len(ids) == h["count"] and key(ids) == h["edition"], "Incomplete collection")

    def run(self, q, args=()):
        return self.conn.execute(q if self.store.local else q.replace("?", "%s"), args)

    def empty(self):
        return not self.run("SELECT 1 FROM private_beta LIMIT 1").fetchone()

    def decode(self, k, i, blob):
        kind, ident, data = json.loads(self.store.box.decrypt(bytes(blob)))
        require((kind, ident) == (k, i), "Unexpected row identity")
        if k == "note":
            require(key(data) == i, "Changed note")
        return data

    def get(self, k, i):
        r = self.run(
            "SELECT data FROM private_beta WHERE kind=? AND id=?", (k, i)
        ).fetchone()
        return self.decode(k, i, r[0]) if r else None

    def all(self, k):
        return {
            i: self.decode(k, i, d)
            for i, d in self.run(
                "SELECT id,data FROM private_beta WHERE kind=? ORDER BY seq", (k,)
            )
        }

    def put(self, k, i, data, until=None):
        require(k not in recovery.DURABLE or until is None, "Do not expire durable state")
        if k == "public":
            self.public_changed = True
        recovery.record(self, k, i, data)
        blob = self.store.box.encrypt(
            json.dumps([k, i, data], ensure_ascii=False).encode()
        )
        if k == "context" and not getattr(self, "context_changed", False):
            # Context updates may change the interpretation without a new note ID.
            import secrets
            self.put("meta", "context_version", secrets.token_hex(16))
            self.context_changed = True
        if k == "receipt":
            seq = self.run(
                "INSERT INTO private_beta(kind,id,data) VALUES(?,?,?) RETURNING seq",
                (k, i, blob),
            ).fetchone()[0]
            self.index_receipt(seq, data)
            return
        if k == "note":
            validate(data)
            require(i == key(data) and until is None, "Immutable note ID")
            for parent in data.get("links", {}):
                require(self.get("note", parent), "Missing referenced note")
            seq = self.run(
                "INSERT INTO private_beta(kind,id,data) VALUES(?,?,?) RETURNING seq",
                (k, i, blob),
            ).fetchone()[0]
            search.add(self, seq, data)
            self.changed = True
            return
        self.run(
            "INSERT INTO private_beta(kind,id,data,until_at) VALUES(?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data,until_at=excluded.until_at",
            (k, i, blob, until),
        )

    def index_receipt(self, seq, data):
        member = data["member"]
        terms = ["receipts:" + member]
        if data["visible"]:
            terms.append(f"shared:{data['at'] // 86400}:{member}")
        for term in terms:
            self.run("INSERT INTO swarm_terms VALUES(?,?)", (search.tag(self, term), seq))

    def receipts(self, member):
        rows = self.run(
            "SELECT r.id,r.data FROM swarm_terms t JOIN private_beta r ON r.seq=t.seq "
            "WHERE t.term=? AND r.kind='receipt' ORDER BY t.seq DESC LIMIT 20",
            (search.tag(self, "receipts:" + member),),
        )
        latest = [self.decode("receipt", i, data) for i, data in rows]
        require(all(r["member"] == member for r in latest), "Wrong receipt owner")
        return latest[::-1]

    def append_batch(self, notes):
        """Bound each COPY statement while preserving one atomic transaction."""
        stream = iter(notes)
        while chunk := list(islice(stream, 5000)):
            self._append_chunk(chunk)

    def _append_chunk(self, notes):
        pending = {}
        external = set()
        for note in notes:
            validate(note)
            ident = key(note)
            require(ident not in pending, "Duplicate batch note")
            for parent in note.get("links", {}):
                if parent not in pending:
                    external.add(parent)
            pending[ident] = note
        if not pending:
            return
        # Thousands of notes can cite one paper. Authenticate each existing
        # parent once per chunk, still rejecting missing and forward links.
        parents = iter(external)
        while batch := list(islice(parents, 400)):
            slots = ",".join("?" for _ in batch)
            found = self.run(f"SELECT id,data FROM private_beta WHERE kind='note' AND id IN ({slots})", batch)
            count = 0
            for parent, blob in found:
                self.decode("note", parent, blob)
                count += 1
            require(count == len(batch), "Missing reference")
        if self.store.local:
            for i, n in pending.items():
                self.put("note", i, n)
            return
        start = self.run("SELECT COALESCE(max(seq),0) FROM private_beta").fetchone()[0]
        with self.conn.cursor().copy("COPY private_beta(kind,id,data) FROM STDIN") as stream:
            for i, n in pending.items():
                recovery.record(self, "note", i, n)
                stream.write_row(("note", i, self.store.box.encrypt(
                    json.dumps(["note", i, n], ensure_ascii=False).encode())))
        added = self.run("SELECT seq,id FROM private_beta WHERE kind='note' AND seq>? ORDER BY seq", (start,)).fetchall()
        require([i for _, i in added] == list(pending), "Batch incomplete")
        search.bulk_index(self, (row for seq, i in added for row in search.postings(self, seq, pending[i])))
        self.changed = True

    def drop(self, k, i):
        require(k != "note", "Immutable note")
        recovery.record(self, k, i, remove=True)
        self.run("DELETE FROM private_beta WHERE kind=? AND id=?", (k, i))

    def record(self):
        notes = self.all("note")
        initial = baseline.BASE if self.get("foundation", "day-zero") else seed()
        result = bundle(notes.values())
        require(
            result["notes"] == notes and initial["notes"].items() <= notes.items(),
            "Incomplete collection",
        )
        return result

    def log(self, action, app, edition):
        import secrets

        self.put(
            "event",
            secrets.token_hex(8),
            {"action": action, "app": app, "at": int(time.time()), "edition": edition},
            int(time.time()) + 7 * 86400,
        )
        self.run(
            "DELETE FROM private_beta WHERE kind='event' AND seq NOT IN (SELECT seq FROM private_beta WHERE kind='event' ORDER BY seq DESC LIMIT 200)"
        )
