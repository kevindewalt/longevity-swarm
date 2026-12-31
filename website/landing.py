"""Public interest list. No sign-in, membership or public read API."""
from contextlib import closing
import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time

ROLES = {"contributor", "researcher", "company", "investor", "philanthropist"}
_lock = threading.Lock()
_attempts = {}
_window = None


def allow(ip):
    """Bound writes and memory in the single gateway process. No persistent IP log."""
    global _window
    with _lock:
        window = int(time.monotonic() // 300)
        if window != _window:
            _attempts.clear()
            _window = window
        if len(_attempts) >= 4096 or _attempts.get(ip, 0) >= 60:
            return False
        _attempts[ip] = _attempts.get(ip, 0) + 1
        return True


def database(data):
    directory = data / "early-access"
    directory.mkdir(mode=0o700, exist_ok=True)
    db = sqlite3.connect(directory / "requests.sqlite", timeout=5)
    db.execute("""CREATE TABLE IF NOT EXISTS requests (
        email TEXT PRIMARY KEY COLLATE NOCASE, created INTEGER NOT NULL,
        roles TEXT NOT NULL DEFAULT '', receipt TEXT UNIQUE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS confirmations (
        email TEXT PRIMARY KEY COLLATE NOCASE, state TEXT DEFAULT 'pending',
        attempted INTEGER)""")
    db.execute("""CREATE INDEX IF NOT EXISTS confirmation_queue ON confirmations(state)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS cancel_confirmation AFTER DELETE ON requests
        BEGIN DELETE FROM confirmations WHERE email=OLD.email; END""")
    # Editing eligibility expires even if the optional follow-up never arrives.
    with db:
        db.execute("UPDATE requests SET receipt=NULL WHERE receipt IS NOT NULL AND created<?",
                   (int(time.time())-3600,))
    return db


def confirmations_enabled():
    return (os.getenv("EARLY_ACCESS_CONFIRM") == "yes"
            and os.getenv("EARLY_ACCESS_VERIFIED") == "yes"
            and bool(os.getenv("EARLY_ACCESS_RESEND_KEY"))
            and valid_address(os.getenv("EARLY_ACCESS_REPLY_TO")))


def valid_address(email):
    if not isinstance(email, str) or len(email) > 254:
        return False
    local, _, domain = email.strip().partition("@")
    if (not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}", local)
            or local.startswith(".") or local.endswith(".") or ".." in local
            or "." not in domain or len(domain) > 253
            or not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                       for label in domain.split("."))):
        return False
    return True


def submit(data, body, ip):
    if not allow(ip):
        return 429, {"ok": False}
    now = int(time.time())
    if set(body) == {"email"}:
        email = body["email"]
        if not valid_address(email):
            return 400, {"ok": False}
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode()).hexdigest()
        with closing(database(data)) as db, db:
            # A repeat request must not disclose or change an existing subscriber.
            inserted = db.execute("""INSERT INTO requests(email,created,receipt) VALUES(?,?,?)
                                    ON CONFLICT(email) DO NOTHING""", (email.strip(), now, digest))
            if inserted.rowcount and confirmations_enabled():
                db.execute("INSERT INTO confirmations(email) VALUES(?)", (email.strip(),))
        return 200, {"ok": True, "receipt": token}
    if set(body) == {"roles", "receipt"}:
        token, roles = body["receipt"], body["roles"]
        if (not isinstance(token, str) or not re.fullmatch(r"[\w-]{43}", token, re.ASCII)
                or not isinstance(roles, list) or not 1 <= len(roles) <= len(ROLES)
                or not all(isinstance(role,str) and role in ROLES for role in roles)):
            return 400, {"ok": False}
        with closing(database(data)) as db, db:
            db.execute("""UPDATE requests SET roles=?, receipt=NULL
                          WHERE receipt=? AND created>=?""",
                       (",".join(sorted(set(roles))), hashlib.sha256(token.encode()).hexdigest(), now-3600))
        return 200, {"ok": True}
    return 400, {"ok": False}


def film(handler, path):
    """Stream a single byte range so Safari can seek without buffering the whole film."""
    size = path.stat().st_size
    start, end = 0, size - 1
    byte_range = handler.headers.get("Range")
    if byte_range:
        match = re.fullmatch(r"bytes=([0-9]{0,16})-([0-9]{0,16})", byte_range)
        if not match or not any(match.groups()):
            return handler.reply(400, {})
        first, last = match.groups()
        if first:
            start = int(first)
            if last:
                end = min(end, int(last))
        else:
            start = max(0, size - int(last))
        if start > end:
            handler.send_response(416)
            handler.send_header("Content-Range", f"bytes */{size}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
    handler.send_response(206 if byte_range else 200)
    if byte_range:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Type", "video/mp4")
    handler.send_header("Cache-Control", "public, max-age=3600")
    remaining = end - start + 1
    handler.send_header("Content-Length", str(remaining))
    handler.end_headers()
    if handler.command == "HEAD":
        return
    with path.open("rb") as stream:
        stream.seek(start)
        try:
            while remaining:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
