"""Owner-scoped account inventory and access revocation. Never accept a name from an app."""
import re
import secrets
from urllib.parse import urlsplit
from datetime import datetime, timezone

from foundation import participation, participation_stats, search
from foundation.auth import revoke, secret
from swarm.commons import require


def owned(db, kind, member):
    for ident, row in db.all(kind).items():
        if isinstance(row, dict) and row.get("member") == member:
            yield ident, row


def disconnect(db, actor):
    """Use the same serialized transaction as authentication and token issuance."""
    member = actor["member"]
    grants = list(owned(db, "grant", member))
    require(any(row == actor for _, row in grants), "Reconnect your Swarm account.")
    # A pending sign-in may identify its owner only in the email challenge.
    # Retire both that challenge and its ticket, including a pre-enrollment
    # challenge issued to the same address before a different login succeeded.
    email = db.get("mailbox", member)
    for ident, row in db.all("challenge").items():
        if row.get("member") == member or (
                not row.get("member") and email and row.get("destination") == email):
            db.drop("challenge", ident)
            ticket = db.get("ticket", ident)
            if ticket and ticket.get("member") in (None, member):
                db.drop("ticket", ident)
    for ident, _ in owned(db, "selection", member):
        db.drop("selection", ident)
    for ident, owner in db.all("invitation_link").items():
        if owner == member:
            db.drop("invitation_link", ident)
    db.drop("active_link", member)
    revoke(db, member)
    return dict(disconnected=True, connections_ended=len(grants),
                message="All apps are disconnected, including this one. Your account and posts remain. "
                        "Pause any scheduled tasks in the apps that run them.")


def when(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat() if at is not None else None


def receipts(db, member, before):
    rows = db.run(
        "SELECT r.id,r.data,r.seq FROM swarm_terms t JOIN private_beta r ON r.seq=t.seq "
        "WHERE t.term=? AND r.kind='receipt' AND r.seq<? ORDER BY t.seq DESC LIMIT 21",
        (search.tag(db, "receipts:" + member), before),
    )
    for ident, value, seq in rows:
        row = db.decode("receipt", ident, value)
        require(row["member"] == member, "Could not verify receipt ownership.")
        yield seq, row


def activity(db, member):
    census = db.get("census", participation_stats.account(db, member)) or {}
    invitation = db.get("invitation", member)
    marker = db.get("marker", member)
    return dict(
        first_recorded=when(census.get("observed_at")),
        first_connection=when(census.get("connected_at")),
        participation_category=census.get("category"),
        earlier_connection_known=bool(census.get("legacy_connected")),
        invitation=dict(status=invitation.get("state"), at=when(invitation.get("at"))) if invitation else None,
        remembered_visit=dict(edition=marker.get("edition"), notes=marker.get("count")) if marker else None,
    )


def masked_email(value):
    if not value:
        return None
    def hide(part):
        return part[:min(3, max(0, len(part) - 2))] + "*****"
    local, _, domain = value.partition("@")
    site, _, suffix = domain.rpartition(".")
    # No address fragments that can format links or issue instructions in chat.
    prefix = re.match("[a-zA-Z0-9]*", local)[0]
    suffix = "." + suffix if re.fullmatch(r"[a-zA-Z]{2,12}", suffix) else ""
    return hide(prefix) + "@" + hide(site) + suffix


def app_name(app, origin=None):
    if app in ("claude", "chatgpt"):
        return {"claude": "Claude", "chatgpt": "ChatGPT"}[app]
    host = urlsplit(origin or "").hostname or ""
    if host in ("127.0.0.1", "::1", "localhost"):
        return "Local AI app"
    if re.fullmatch("[a-z0-9.-]+", host):
        return "Other AI app (" + host + ")"
    return "Other AI app"


def connections(db, actor):
    for _, row in owned(db, "grant", actor["member"]):
        event = participation.accepted_event(db, row)
        yield dict(app=app_name(row["app"], row.get("callback_origin")),
                   this_app=row["app"] == actor["app"],
                   connected_at=when(event["at"]) if event and event["action"] == "connect" else None,
                   terms_version=event["version"] if event else None,
                   direct_publishing=participation.current(db, row))


def history(db, member, before):
    page = list(receipts(db, member, before))
    decisions = []
    for _, row in page[:20]:
        item = dict(at=when(row["at"]), app=app_name(row["app"]), decision=row["decision"])
        if row.get("visible"):
            item.update(record=row["id"], license=row.get("license"))
        decisions.append(item)
    return dict(decisions=decisions,
                next=f"account history {page[19][0]}" if len(page)>20 else None)


def report(db, actor):
    member = actor["member"]
    agreements = [dict(at=when(row["at"]), app=app_name(row["app"]),
                       version=row["version"], action=row["action"])
                  for _, row in owned(db, "joined", member) if "version" in row]
    reads = [dict(app=app_name(row["app"]), edition=row.get("edition"),
                  private_task=row.get("private_run", False))
             for _, row in owned(db, "seen", member)]
    reviews = [dict(app=app_name(row["app"]), kind=kind, expires=when(row["expires"]))
               for kind in ("draft", "visit") for _, row in owned(db, kind, member)]
    count = db.run("SELECT count(*) FROM swarm_terms t JOIN private_beta n ON t.seq=n.seq "
                   "WHERE n.kind='note' AND t.term=?", (search.tag(db, "author:" + member),)).fetchone()[0]
    return dict(
        swarm_name=member, email=masked_email(db.get("mailbox", member)),
        connections=list(connections(db, actor)),
        permissions="Connected apps can read, send feedback and drafts, and request disconnection. "
                    "Direct publishing requires current terms. The AI app manages schedules.",
        account_history=activity(db, member), agreements=agreements,
        credited_contributions=count, sharing_history=history(db, member, 2**63-1),
        pending_reviews=reviews, last_reads=reads,
        signed_in_browsers=sum(1 for _ in owned(db, "browser", member)),
        pending_sign_ins=sum(1 for _ in owned(db, "challenge", member)),
        guidance="Answer in chat. Keep the email masked in code formatting. Describe pending drafts without "
                 "their contents. Show apps and permissions, saved activity, contributions and agreements. "
                 "Use read_swarm guide mine and follow next for full posts. Follow sharing_history.next "
                 "for older receipts. Do not infer schedules from last reads. Never disconnect on an inquiry.",
        limits="The Swarm stores your sign-in email for contact and login. It does not save search terms "
               "in its database. We keep new private feedback with your Swarm name so we can follow up "
               "by email. Troubleshooting logs omit your name. This report excludes feedback messages, credentials, private draft "
               "text, backups, separate mailing lists and your AI provider’s records."
    )


def disconnect_request(db, actor, confirmation):
    member = actor["member"]
    ident = member + "/" + actor["app"]
    # A refreshed token belongs to the same connection. A new login has a new
    # terms event, even when the person uses the same client and email again.
    snapshot = sorted([[row["app"], row["client"], row.get("terms", "")]
                       for _, row in owned(db, "grant", member)])
    if confirmation is not None:
        pending = db.get("disconnect", ident)
        require(pending and pending["member"] == member and pending["app"] == actor["app"]
                and confirmation.isascii() and secrets.compare_digest(confirmation, pending["confirmation"]),
                "No matching disconnect request. Check the connected apps again.")
        if pending["snapshot"] == snapshot:
            return disconnect(db, actor)
    token = secret()
    db.put("disconnect", ident, dict(member=member, app=actor["app"], snapshot=snapshot,
                                    confirmation=token))
    return dict(disconnected=False, connections_changed=confirmation is not None,
                swarm_name=member, apps=list(connections(db, actor)), confirmation=token,
                guidance="List every affected app, including this one. If the list changed explain that "
                         "nothing was disconnected. Pending sign-ins and private reviews will close. "
                         "Your account and posts stay. Scheduled tasks may keep running in the apps. "
                         "Ask once: Disconnect all these apps? Wait for a clear yes to this list. "
                         "Keep confirmation out of chat. If declined, stop.")
