"""Account transitions stay private. Only aggregate answers leave this module."""

from collections import Counter, defaultdict
from statistics import median

from foundation.invitations import owner_delivery
from foundation.measures import pct
from foundation.search import tag

DAY = 86400


def account(db, member):
    return tag(db, "metrics-account:" + member).hex()


def observe(db, member, at, event):
    # Durable evidence of first completed exchange. Token refreshes do not count.
    ident = account(db, member)
    row = db.get("census", ident) or {"observed_at": at}
    if event == "existing":
        row["legacy_connected"] = True
    elif event == "connected":
        if row.get("connected_at") or row.get("legacy_connected"):
            return
        row["connected_at"] = at
    elif event == "disabled":
        row["disabled_at"] = at
    db.put("census", ident, row)


def initialize(db, now):
    # Remove old account labels in the same transaction as the new opening
    # checkpoint. Keep first observations, disabled dates and all receipts.
    if not db.get("metrics_meta", "account_labels_removed"):
        for ident, row in db.all("census").items():
            if "category" in row:
                del row["category"]
                db.put("census", ident, row)
        db.put("metrics_meta", "account_labels_removed", True)

    if db.get("metrics_meta", "since") is not None:
        return
    for name in {g["member"] for g in db.all("grant").values()}:
        observe(db, name, now, "existing")
    # A pre-existing account without a live grant has no reliable first-use date.
    for name in db.all("member"):
        if not db.get("census", account(db, name)):
            db.put(
                "census", account(db, name), {"observed_at": now}
            )
    db.put("metrics_meta", "since", now)


def census(db):
    invitations = {
        account(db, name): {
            "at": v["at"],
            "accepted_at": v.get("accepted_at"),
            "state": v["state"],
        }
        for name, v in db.all("invitation").items()
        if not owner_delivery(v)
    }
    return db.all("census"), invitations, db.get("metrics_meta", "since")


def account_audit(db, state, events):
    """Operator totals only. Compare every account to connection and receipt evidence."""
    rows = state[0]
    members = db.all("member").keys()
    disabled = db.all("disabled").keys()
    known = {account(db, name) for name in members | disabled}
    granted = [g["member"] for g in db.all("grant").values()]
    current = set(granted)
    mail = db.all("mailbox")
    contributors = {e["who"] for e in events.values()}
    return {
        "enabled": len(members),
        "disabled": len(disabled),
        "with_current_app": len(current & members),
        "without_current_app": len(members - current),
        "current_app_grants": len(granted),
        "multiple_apps": len({k for k, n in Counter(granted).items() if n > 1}),
        "missing_mailbox": len(members - mail.keys()),
        "duplicate_mailboxes": len(mail) - len(set(mail.values())),
        "orphan_mailboxes": len(mail.keys() - members),
        "orphan_grants": len(current - members),
        "enabled_and_disabled": len(members & disabled),
        "enabled_without_observation": sum(account(db, k) not in rows for k in members),
        "orphan_observations": len(rows.keys() - known),
        "remaining_labels": sum("category" in r for r in rows.values()),
        "grants_without_connection_record": sum(
            not (r.get("connected_at") or r.get("legacy_connected"))
            for r in (rows.get(account(db, name), {}) for name in current)
        ),
        "unmatched_contributors": len(contributors - known),
        "contributors": len(contributors),
        "public_receipts": len(events),
        "owner_only_mail": sum(owner_delivery(r) for r in db.all("invitation").values()),
    }


def middle(values):
    return round(median(values), 3) if values else None


def membership(state, events, start, end):
    rows, invites, since = state
    if since is None or end <= since:
        return (
            {"status": "unavailable", "reason": "Account coverage had not started."},
            {},
        )
    rows = {k: r for k, r in rows.items() if r["observed_at"] < end}
    connected = {
        k
        for k, r in rows.items()
        if r.get("legacy_connected") or r.get("connected_at", end) < end
    }
    disabled = {k for k, r in rows.items() if r.get("disabled_at", end) < end}
    # Only dated exchanges can establish a new connection or an invitation delay.
    exchanges = {k: rows[k]["connected_at"] for k in connected if "connected_at" in rows[k]}
    # Every event is a verified public receipt, including those before tracking.
    dates = defaultdict(list)
    for e in events.values():
        if e["at"] < end:
            dates[e["who"]].append(e["at"])
    for series in dates.values():
        series.sort()
    active = {
        k: [t for t in ts if start <= t < end]
        for k, ts in dates.items()
        if ts[-1] >= start
    }
    first = sum(ts[0] >= start for ts in dates.values())
    during = [e for e in events.values() if start <= e["at"] < end]
    repeat = [
        (ts[1] - ts[0]) / DAY
        for ts in dates.values()
        if len(ts) > 1 and start <= ts[1] < end
    ]
    accounts = {
        "coverage_from_utc_epoch": since,
        "enabled_connected_accounts": len(connected - disabled),
        "definition": "Enabled accounts with a recorded connection, even if later disconnected. "
                      "First connections before tracking have no date. Contributions count every public receipt. "
                      "One person may have several accounts or apps.",
        "newly_connected": sum(start <= t < end for t in exchanges.values()),
        "disabled": sum(start <= rows[k].get("disabled_at", end) < end for k in connected),
        "unique_contributing_accounts": len(active),
        "new_contributors": first,
        "returning_contributors": len(active) - first,
        "repeat_donors": sum(len(ts) > 1 for ts in active.values()),
        "donating_on_multiple_days": sum(
            len({t // DAY for t in ts}) > 1 for ts in active.values()
        ),
        "contributing_days": len({e["at"] // DAY for e in during}),
        "eligible_donations": len(during),
        "distinct_question_donors": len({e["who"] for e in during if e["question"]}),
        "distinct_finding_donors": len({e["who"] for e in during if not e["question"]}),
        "median_donations_per_contributing_account": middle(
            [len(ts) for ts in active.values()]
        ),
        "donations_per_contributing_account": round(len(during) / len(active), 3)
        if active
        else None,
        "median_days_to_second_donation": middle(repeat),
    }
    for days in (7, 30):
        mature = [
            ts for ts in dates.values() if start <= ts[0] and ts[0] + days * DAY <= end
        ]
        returned = sum(
            any(t // DAY != ts[0] // DAY and t < ts[0] + days * DAY for t in ts[1:])
            for ts in mature
        )
        accounts[f"return_{days}d"] = {
            "eligible": len(mature),
            "returned": returned,
            "rate_pct": pct(returned, len(mature)),
        }
    invited = {k: r for k, r in invites.items() if r["at"] < end}
    joined = {k for k in invited if k in exchanges and invited[k]["at"] <= exchanges[k]}
    donors = {k for k in joined if k in dates and dates[k][0] >= exchanges[k]}
    accepted = sum(
        bool(r.get("accepted_at") and r["accepted_at"] < end) for r in invited.values()
    )
    ops = {
        "invited_unique": len(invited),
        "selected": None,
        "sender_accepted": accepted,
        "sender_outcome_unknown": len(invited) - accepted,
        "connected_ever": len(joined),
        "connected_no_donation": len(joined - donors),
        "donated_once_or_more": len(donors),
        "donated_twice_or_more": sum(len(dates[k]) > 1 for k in donors),
        "donated_on_multiple_days": sum(
            len({t // DAY for t in dates[k]}) > 1 for k in donors
        ),
        "invited_to_connected_pct": pct(len(joined), len(invited)),
        "invited_to_donor_pct": pct(len(donors), len(invited)),
        "connected_to_donor_pct": pct(len(donors), len(joined)),
        "median_hours_invite_to_connect": middle(
            [(exchanges[k] - invited[k]["at"]) / 3600 for k in joined]
        ),
        "median_hours_connect_to_donation": middle(
            [(dates[k][0] - exchanges[k]) / 3600 for k in donors]
        ),
        "connected_before_tracking": sum(bool(r.get("legacy_connected")) for r in rows.values()),
        "without_connection_evidence": len(rows) - len(connected),
    }
    for days in (7, 30):
        matured = {k for k, v in invited.items() if v["at"] + days * DAY <= end}
        connected_in_time = {
            k for k in matured & joined if exchanges[k] < invited[k]["at"] + days * DAY
        }
        donated_in_time = {
            k for k in matured & donors if dates[k][0] < invited[k]["at"] + days * DAY
        }
        ops[f"invitation_{days}d"] = {
            "eligible": len(matured),
            "pending": len(invited) - len(matured),
            "connected": len(connected_in_time),
            "donated": len(donated_in_time),
            "donation_pct": pct(len(donated_in_time), len(matured)),
        }
    return accounts, ops


def followthrough(events, start, end, observed_until):
    """Cohort by donation time. Replies can come after cohort end, through observation cutoff."""
    cohort = {i: e for i, e in events.items() if start <= e["at"] < end}
    questions = {i for i, e in cohort.items() if e["question"]}
    answered, self_replies = {}, set()
    used = defaultdict(set)
    for e in events.values():
        if e["at"] >= observed_until:
            continue
        for i, verb in e["links"].items():
            if i not in cohort or cohort[i]["at"] > e["at"]:
                continue
            if e["who"] == cohort[i]["who"]:
                if i in questions and e["sourced"]:
                    self_replies.add(i)
                continue
            if i in questions and e["sourced"]:
                delay = e["at"] - cohort[i]["at"]
                answered[i] = min(delay, answered.get(i, delay))
            if i not in questions:
                used[verb].add(i)
    result = {
        "member_questions": len(questions),
        "with_peer_sourced_reply": len(answered),
        "self_reply_without_peer": len(self_replies - answered.keys()),
        "distinct_notes_built_on": len(set().union(*used.values())),
        "member_notes_used_by_others": len(used["uses"]),
        "member_notes_challenged_by_others": len(used["challenges"]),
        "member_notes_corrected_by_others": len(used["corrects"]),
        "interpretation": "Direct links from another account show follow-through. They cannot establish benefit, independence or scientific agreement.",
    }
    for days in (7, 30):
        mature = {
            i for i in questions if cohort[i]["at"] + days * DAY <= observed_until
        }
        delays = [
            answered[i] / 3600
            for i in mature
            if answered.get(i, days * DAY) < days * DAY
        ]
        result[f"within_{days}d"] = {
            "eligible": len(mature),
            "pending": len(questions - mature),
            "with_peer_sourced_reply": len(delays),
            "rate_pct": pct(len(delays), len(mature)),
            "median_hours_to_first_peer_reply": middle(delays),
        }
    return result
