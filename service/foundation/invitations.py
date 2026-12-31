"""Private invitations only. No automatic sending on selection or sign-in."""

import asyncio
import os
import re
import secrets
from html import escape
from pathlib import Path

import httpx

from foundation.domains import PUBLIC as BETA
from foundation.getting_started import MODEL_TIP, starter
from foundation.admission import address, test_recipient
from foundation.auth import now, secret
from connector.pairing import fingerprint

LIMIT = 100
TEMPLATE = Path(__file__).with_name("invitation.txt").read_text(encoding="utf-8")


def eligible(db, member, target):
    """Check first-use eligibility without creating a credential."""
    if not target or db.get("mailbox", member) != target or not db.get("member", member):
        return False
    if db.get("joined", member) or any(
        grant["member"] == member for grant in db.all("grant").values()
    ):
        return False
    return True


def issue_link(db, origin, member, target):
    """Only for explicit legacy link requests. Never put a credential in an AI prompt."""
    if not eligible(db, member, target):
        return None
    token = secret()
    digest = fingerprint(token)
    expiry = now() + 7 * 86400
    db.put("invitation_link", digest, member, expiry)
    db.put("active_link", member, digest, expiry)
    return origin + "/welcome#" + token


def owner(db, digest):
    member = db.get("invitation_link", digest)
    if (member and db.get("active_link", member) == digest
            and db.get("member", member) and db.get("mailbox", member)):
        return member


def selected(db, proof, app):
    hold = db.get("selection", fingerprint(proof))
    if hold and hold["app"] == app and owner(db, hold["claim"]) == hold["member"]:
        return hold


def render_invitation(origin, *, test=False):
    subject, body = TEMPLATE.split("\n\n", 1)
    text = body.format(model_tip=MODEL_TIP, prompt=starter(origin))
    html = "".join(f"<p>{escape(part)}</p>" for part in text.strip().split("\n\n"))
    return {
        "subject": ("[Test] " if test else "") + subject.removeprefix("Subject: "),
        "text": text,
        "html": html,
    }


def sender(origin):
    """Require an explicit release and a verified, monitored sender configuration."""
    mode = os.getenv("BETA_INVITES")
    key = os.getenv("BETA_SMTP_PASSWORD")
    reply = address(os.getenv("BETA_INVITE_REPLY"))
    name = "Longevity Swarm <hello@mail.longevityswarm.com>"
    if not (
        origin == BETA
        and mode in ("test", "enabled")
        and os.getenv("BETA_SMTP_HOST") == "smtp.resend.com"
        and os.getenv("BETA_SMTP_FROM") == name
        and reply
        and key
    ):
        return None

    def send(service, member, to, token):
        if service != BETA or (mode == "test" and not test_recipient(to, reply)):
            raise ValueError("Wrong invitation host or test inbox")
        message = {
            "from": name,
            "reply_to": reply,
            "to": [to],
            **render_invitation(service, test=mode == "test"),
        }
        response = httpx.post(
            "https://api.resend.com/emails",
            json=message,
            headers={"Authorization": "Bearer " + key, "Idempotency-Key": token},
            timeout=8,
            follow_redirects=False,
            trust_env=False,
        )
        response.raise_for_status()
        data = response.json()
        return data.get("id") if isinstance(data, dict) else None

    send.test_inbox = reply if mode == "test" else None
    return send


def owner_delivery(row):
    # Read old delivery receipts without assigning a category to the account.
    return bool(row.get("owner_only") or row.get("test"))


def reserved(db):
    # Keep all receipts for replay protection. A retired rehearsal takes no
    # place in the cohort. A real attempt always counts, even if unresolved.
    return {
        member for member, row in db.all("invitation").items() if not owner_delivery(row)
    }


async def dispatch(store, send, member, target):
    test_inbox = getattr(send, "test_inbox", None)
    # Serialize the claim, never the network call. A restart can leave an
    # unknown result. Only inspection of provider history can resolve it.
    with store.tx() as db:
        if (
            not send
            or not db.get("member", member)
            or not target
            or (test_inbox and not test_recipient(target, test_inbox))
            or db.get("mailbox", member) != target
        ):
            return None
        previous = db.get("invitation", member)
        if previous:
            return previous
        if len(reserved(db)) >= LIMIT:
            return None
        if not eligible(db, member, target):
            return None
        attempt = {"state": "unknown", "at": now(), "key": secrets.token_hex(16)}
        if test_inbox:
            attempt["owner_only"] = True
        db.put("invitation", member, attempt)
    try:
        receipt = await asyncio.to_thread(
            send, store.public_origin, member, target, attempt["key"]
        )
    except (httpx.HTTPError, OSError, ValueError):
        return attempt
    if not isinstance(receipt, str) or not re.fullmatch(
        r"[a-zA-Z0-9_-]{1,128}", receipt
    ):
        return attempt
    result = dict(attempt, state="accepted", receipt=receipt, accepted_at=now())
    with store.tx() as db:
        db.put("invitation", member, result)
    return result
