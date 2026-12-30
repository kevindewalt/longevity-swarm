"""Verify control in the app's OAuth browser, never in chat."""

import hashlib
import hmac
import os
import re
import secrets
from email.message import EmailMessage
from html import escape

from foundation.auth import now
from foundation.views import AGREE, page
from foundation.getting_started import smtp_transport


def address(value):
    # Same address syntax as early access. Retain the actual delivery address.
    if not isinstance(value, str) or len(value) > 254:
        return None
    local, _, domain = value.strip().partition("@")
    if (
        not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}", local)
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or "." not in domain
        or len(domain) > 253
        or not all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
            for label in domain.split(".")
        )
    ):
        return None
    return local + "@" + domain.lower()


def enroll(db, member, email):
    email = address(email)
    if not email or db.get("disabled", member):
        return False
    # The address lives only inside an encrypted row. No mailbox in the row key.
    if db.get("mailbox", member):
        return db.get("mailbox", member) == email
    if db.get("member", member) or any(
        email.lower() == stored.lower() for stored in db.all("mailbox").values()
    ):
        return False
    db.put("mailbox", member, email)
    db.put("member", member, True)
    return True


def test_recipient(to, inbox):
    """An optional exact catchall domain extends only the configured test inbox."""
    normalized = address(to)
    if not inbox or not normalized or to != to.strip():
        return False
    domain = normalized.partition("@")[2]
    return normalized == inbox or hashlib.sha256(domain.encode()).hexdigest() == os.getenv(
        "BETA_TEST_DOMAIN_SHA256"
    )


def smtp_sender(*, registration=False):
    send = smtp_transport()
    if not send:
        return None
    owner_only = not registration and os.getenv("BETA_INVITES") == "test"
    inbox = address(os.getenv("BETA_INVITE_REPLY"))
    if owner_only and not inbox:
        return None

    def deliver(to, label, code):
        if not address(to) or to.strip() != to or (owner_only and not test_recipient(to, inbox)):
            raise ValueError("Invalid sign-in destination")
        msg = EmailMessage()
        msg["Subject"] = "Your Longevity Swarm sign-in code"
        msg.set_content(
            f"Enter {code} on the Longevity Swarm page you opened from {label}. "
            "It expires in five minutes or when that connection closes. "
            "Never paste it in chat. If you didn't start this connection, ignore this message."
        )
        send(to, msg)

    return deliver


def identify(label, invalid=False, *, destination=""):
    return page(
        f"Connect {label}",
        ('<p role="alert">Check your email address and try again.</p>' if invalid else "")
        + (f"<p>After sign-in you’ll return to <b>{escape(destination)}</b>.</p>" if destination else "")
        + AGREE + """<p>We’ll email you a code to join or sign in. Use the same address each time to keep your contributions together.</p>
<form method="post"><label>Email<br><input name="email" type="email" autocomplete="email" maxlength="254" required></label>
<br><button name="step" value="send">Email me a code</button></form>""",
    )


def challenge(
    message="Look for an eight-digit code from Longevity Swarm.",
):
    return page(
        "Check your email",
        f"""<p>{escape(message)} Enter the latest code here within five minutes. Never paste it into chat.</p>
<form method="post"><label>Sign-in code<br><input name="code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{{8}}" required></label>
{AGREE}<button name="step" value="verify">Verify email</button></form>
<p>No email? Check spam or try again below. We send at most one code per minute.</p>
<a class="secondary" href="">Re-enter or change email</a>""",
    )


def mailbox_key(db, email):
    # Keep email out of database keys, including for addresses with no account yet.
    return hmac.digest(db.store.index_key, b"registration:" + email.lower().encode(), "sha256").hex()


def issue(db, ticket, email, browser_id):
    email = address(email)
    # A typo or a different address must not leave a previous code selected.
    # A quick repeat from the same browser can still use its original message.
    previous = db.get("challenge", ticket)
    if previous:
        db.drop("challenge", ticket)
    if not email:
        return
    # Existing accounts always receive mail at the stored address.
    matches = [
        (member, stored)
        for member, stored in db.all("mailbox").items()
        if stored.lower() == email.lower()
    ]
    if len(matches) > 1:
        matches = [entry for entry in matches if entry[1] == email]
        if len(matches) != 1:
            return
    member, destination = matches[0] if matches else (None, email)
    if member and (not db.get("member", member) or db.get("disabled", member)):
        return
    key = mailbox_key(db, destination)
    if not member and key in db.all("disabled").values():
        return
    cooldown = member or key
    if db.get("cooldown", cooldown):
        if (previous and previous["member"] == member
                and previous.get("destination") == destination
                and previous["browser"] == browser_id):
            db.put("challenge", ticket, previous, previous["expires"])
        return
    code = f"{secrets.randbelow(100000000):08d}"
    db.put("cooldown", cooldown, True, now() + 60)
    db.put(
        "challenge",
        ticket,
        {
            "member": member,
            "destination": destination,
            "browser": browser_id,
            "code": code,
            "left": 5,
            "expires": now() + 300,
        },
        now() + 300,
    )
    return destination, code


def verify(db, ticket, submitted, browser_id):
    row = db.get("challenge", ticket)
    if not row or row["browser"] != browser_id:
        return None
    if not (
        isinstance(submitted, str)
        and re.fullmatch("[0-9]{8}", submitted)
        and secrets.compare_digest(row["code"], submitted)
    ):
        row["left"] -= 1
        if row["left"] <= 0:
            db.drop("challenge", ticket)
        else:
            db.put("challenge", ticket, row, row["expires"])
        return None
    db.drop("challenge", ticket)
    member = row["member"]
    email = row.get("destination")
    if member:
        if (db.get("member", member) and not db.get("disabled", member)
                and db.get("mailbox", member) == email):
            return member
        return None
    # Verification and enrollment run in one serialized store transaction.
    # A concurrent enrollment must never attach this ticket to another identity.
    if not email or mailbox_key(db, email) in db.all("disabled").values():
        return None
    member = secrets.choice(("Cedar", "Alder", "Aspen", "Birch", "Rowan", "Willow")) + "-" + secrets.token_hex(4)
    if enroll(db, member, email):
        return member
    return None
