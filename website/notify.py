"""New signup acknowledgements and separate operator-only launch notices."""
import argparse
from contextlib import closing
from getpass import getpass
import hashlib
import http.client
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

from landing import confirmations_enabled, database, valid_address

DAILY_LIMIT = 50


def deliver(message, token):
    connection = http.client.HTTPSConnection("api.resend.com", timeout=12)
    with closing(connection):
        connection.request("POST", "/emails", json.dumps(message), {
            "Authorization": "Bearer " + os.environ["EARLY_ACCESS_RESEND_KEY"],
            "Content-Type": "application/json",
            "User-Agent": "LongevitySwarm/1",
            "Idempotency-Key": token,
        })
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            raise OSError("Reconcile with provider")
        identifier = json.load(response).get("id")
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("Missing provider receipt")
        return identifier


def send(data, requested=None, *, confirmation=False):
    test = requested is None
    verified = os.getenv("EARLY_ACCESS_VERIFIED") == "yes"
    address = os.getenv("EARLY_ACCESS_TEST_TO") if test else requested
    reply = os.getenv("EARLY_ACCESS_REPLY_TO")
    if not os.getenv("EARLY_ACCESS_RESEND_KEY") or not valid_address(address):
        return "closed"
    if (not test or verified) and not valid_address(reply):
        return "closed"
    folder = data / "early-access"
    if test:
        folder.mkdir(mode=0o700, exist_ok=True)
    else:
        if confirmation:
            if not confirmations_enabled():
                return "closed"
        elif not verified or os.getenv("EARLY_ACCESS_OPEN") != "yes":
            return "closed"
        uri = (folder / "requests.sqlite").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as requests:
            row = requests.execute("SELECT email FROM requests WHERE email=?", (address.strip(),)).fetchone()
        if not row:
            return "missing"
        address = row[0]

    sandbox = test and not verified
    sender = "onboarding@resend.dev" if sandbox else "hello@mail.longevityswarm.com"
    if confirmation:
        subject = "You’re on the list for Longevity Swarm"
        text = (
            "Thanks for signing up for early access to Longevity Swarm.\n\n"
            "We’ll email you when early access opens. Then you can put your spare AI "
            "to work on aging research or bring a question of your own.\n\n"
            "https://longevityswarm.com/\nLifespan Research Institute\n\n"
            "If you didn’t sign up or would like to leave the list, reply with “remove”."
        )
    else:
        subject = "Longevity Swarm early access is open"
        text = (
            "You asked us to let you know when you could join the Longevity Swarm. "
            "Early access is open.\n\n"
            "Put your spare AI to work on aging research or bring a question of your own.\n\n"
            "Get started at https://longevityswarm.com/\n\n"
            "Lifespan Research Institute\n\n"
            "This is the one-time notice requested on longevityswarm.com. "
            "If you didn’t request it, you can ignore this email."
        )
    message = {
        "from": f"Longevity Swarm <{sender}>",
        "to": [address.strip()],
        "subject": ("[Test] " if test else "") + subject,
        "text": ("Delivery test only. Sample email follows.\n\n" if test else "") + text,
        "reply_to": address.strip() if sandbox else reply.strip(),
    }
    kind = "confirmation" if confirmation else "launch"
    if test:
        kind += "-sandbox" if sandbox else "-test"
    token = "early-access-" + kind + "-" + hashlib.sha256(address.strip().lower().encode()).hexdigest()
    # Commit before contacting the provider. Crashes and lost replies require review.
    with closing(sqlite3.connect(folder / "notices.sqlite")) as ledger:
        with ledger:
            ledger.execute("""CREATE TABLE IF NOT EXISTS notices (
                token TEXT PRIMARY KEY, started TEXT DEFAULT CURRENT_TIMESTAMP, provider_id TEXT)""")
            if not ledger.execute("INSERT OR IGNORE INTO notices(token) VALUES(?)", (token,)).rowcount:
                return "held"
        try:
            receipt = deliver(message, token)
        except (OSError, http.client.HTTPException, ValueError, AttributeError):
            return "unknown"
        with ledger:
            ledger.execute("UPDATE notices SET provider_id=? WHERE token=?", (receipt, token))
    return "accepted"


def process_one(data):
    if not confirmations_enabled():
        return "closed"
    with closing(database(data)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT email FROM confirmations WHERE state='pending'
                                ORDER BY rowid LIMIT 1""").fetchone()
            if not row:
                return "empty"
            now = int(time.time())
            attempts = db.execute("SELECT count(*) FROM confirmations WHERE attempted>?",
                                  (now - 86400,)).fetchone()[0]
            if attempts >= DAILY_LIMIT:
                return "limited"
            db.execute("UPDATE confirmations SET state='sending', attempted=? WHERE email=?",
                       (now, row[0]))
        # Do not hold a write lock across the network call. A crash leaves a visible hold.
        outcome = send(data, row[0], confirmation=True)
        with db:
            db.execute("UPDATE confirmations SET state=? WHERE email=? AND state='sending'",
                       (outcome, row[0]))
        return outcome


def worker(data):
    while confirmations_enabled():
        try:
            result = process_one(data)
        except (sqlite3.Error, OSError):
            result = "storage-error"
        if result not in ("accepted", "empty"):
            print("Early access confirmation:", result, file=sys.stderr)
            time.sleep(60)
        else:
            time.sleep(1)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--test", action="store_true")
    mode.add_argument("--test-confirmation", action="store_true")
    mode.add_argument("--send-one", action="store_true")
    args = parser.parse_args()
    if args.send_one and not sys.stdin.isatty():
        parser.error("Use a private interactive shell")
    target = getpass("Approved subscriber address: ") if args.send_one else None
    try:
        result = send(Path(os.getenv("LRI_DATA", "/var/data/lri")), target,
                      confirmation=args.test_confirmation)
    except (sqlite3.Error, OSError):
        sys.exit("Storage error. Check provider history before retrying.")
    print(result)
    sys.exit(0 if result == "accepted" else 1)
