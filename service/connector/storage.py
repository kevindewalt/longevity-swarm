"""One encrypted, locked snapshot for a bounded two-reader experiment."""

import base64
import hashlib
import json
import sqlite3
from contextlib import contextmanager

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from mcp.server.auth.provider import AccessToken
from mcp.shared.auth import OAuthClientInformationFull

from connector.record import PEOPLE
from swarm.commons import bundle, key, require


class State:
    """Transactions contain only synchronous operations. Never hold one across a model call."""

    def __init__(self, room, pairing, recent, access, material, *, database=None, local=None):
        require(bool(database) != bool(local), "Choose one test store.")
        require(len(material) >= 32, "Use a generated storage key.")
        self.cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(material.encode()).digest()))
        self.room, self.pairing, self.recent, self.access = room, pairing, recent, access
        self.local, self.database = local, database
        with self.connection() as db:
            if local:
                exists = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='swarm_return'"
                ).fetchone()
            else:
                db.execute("SELECT pg_advisory_xact_lock(759321)")
                exists = db.execute("SELECT to_regclass('swarm_return')").fetchone()[0]
            if not exists:
                db.execute(
                    "CREATE TABLE swarm_return (singleton INTEGER PRIMARY KEY CHECK (singleton=1), payload BYTEA NOT NULL)"
                )
                db.execute(
                    "INSERT INTO swarm_return VALUES (1, ?)"
                    if local
                    else "INSERT INTO swarm_return VALUES (1, %s)",
                    (self.pack(),),
                )
            self.restore(self.locked(db))

    @contextmanager
    def connection(self):
        if self.local:
            db = sqlite3.connect(self.local)
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    yield db
            finally:
                db.close()
        else:
            try:
                with psycopg.connect(
                    self.database,
                    sslmode="require",
                    connect_timeout=5,
                    options="-c statement_timeout=5000",
                ) as db:
                    yield db
            except psycopg.Error:
                raise RuntimeError("Trial storage unavailable. Keep your last verified copy.") from None

    def locked(self, db):
        row = db.execute(
            "SELECT payload FROM swarm_return WHERE singleton=1" + ("" if self.local else " FOR UPDATE")
        ).fetchone()
        require(row, "Missing trial state. Do not initialize a replacement.")
        return bytes(row[0])

    def pack(self):
        r, p = self.room, self.pairing
        # Keep insertion order, which also records the approval order of linked notes.
        data = {
            "version": 1,
            "origin": r.origin,
            "seed": r.public["edition"],
            "instance": r.instance,
            "edition": r.edition(),
            "rows": r.rows,
            "writes": r.writes,
            "decisions": r.decisions,
            "reads": r.reads,
            "confirmed": r.confirmed,
            "clients": {i: v.model_dump(mode="json") for i, v in p.clients.items()},
            "grants": {i: v.model_dump(mode="json", exclude={"token"}) for i, v in p.tokens.items()},
            "recent": self.recent,
            "access": self.access,
        }
        return self.cipher.encrypt(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode())

    def restore(self, blob):
        r, p = self.room, self.pairing
        try:
            s = json.loads(self.cipher.decrypt(blob))
        except InvalidToken:
            raise ValueError("Invalid trial state. Refusing to reset.") from None
        require(
            (s["version"], s["origin"], s["seed"]) == (1, r.origin, r.public["edition"]),
            "Wrong trial or seed.",
        )
        rows = s["rows"]
        require(bundle(rows.values()) == {"notes": rows, "edition": s["edition"]}, "Corrupt edition.")
        require(r.public["notes"].items() <= rows.items(), "Missing public note.")
        writes = s["writes"]
        require(set(writes) == set(rows) - set(r.public["notes"]), "Missing credit.")
        authorized = {}
        known = dict.fromkeys(r.public["notes"])
        editions = {r.public["edition"]}
        for decision in s["decisions"].values():
            i, who = decision["id"], decision["writer"]
            if decision["decision"] == "approve":
                require(
                    i not in known
                    and rows[i]["by"] == PEOPLE[who]
                    and rows[i]["links"].keys() <= known.keys(),
                    "Invalid history.",
                )
                authorized[i] = who
                known[i] = None
            else:
                require(decision["decision"] == "refuse", "Unknown decision.")
            expected = key(sorted(known))
            require(decision["edition"] == expected, "Invalid receipt.")
            editions.add(expected)
        require(list(writes.items()) == list(authorized.items()), "Incorrect write order.")
        require(
            set(s["reads"].values()) <= editions and set(s["confirmed"].values()) <= editions,
            "Unknown visit.",
        )
        clients = {i: OAuthClientInformationFull.model_validate(v) for i, v in s["clients"].items()}
        grants = {i: AccessToken(token="", **v) for i, v in s["grants"].items()}
        require(
            all(
                g.client_id in clients and g.resource == p.resource and g.subject in PEOPLE
                for g in grants.values()
            ),
            "Grant outside trial.",
        )
        for name in ("instance", "rows", "writes", "decisions", "reads", "confirmed"):
            setattr(r, name, s[name])
        p.clients, p.tokens = clients, grants
        p.expire()
        self.recent.clear()
        self.recent.update(s["recent"])
        self.access[:] = s["access"]

    @contextmanager
    def transaction(self, write=True):
        with self.connection() as db:
            before = self.locked(db)
            self.restore(before)
            try:
                yield
                if write:
                    db.execute(
                        "UPDATE swarm_return SET payload=? WHERE singleton=1"
                        if self.local
                        else "UPDATE swarm_return SET payload=%s WHERE singleton=1",
                        (self.pack(),),
                    )
            except Exception:
                self.restore(before)
                raise
