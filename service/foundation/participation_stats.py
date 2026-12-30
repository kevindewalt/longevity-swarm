"""Account transitions stay private. Only aggregate answers leave this module."""

import os
from collections import defaultdict
from statistics import median

from foundation.admission import test_recipient
from foundation.measures import pct
from foundation.search import tag

DAY = 86400


def account(db, member):
    return tag(db, "metrics-account:" + member).hex()


def observe(db, member, at, event):
    # Durable evidence of first completed exchange. Token refreshes do not count.
    ident = account(db, member)
    row = db.get("census", ident)
    if not row:
        email = db.get("mailbox", member) or ""
        invite = db.get("invitation", member) or {}
        test = invite.get("test") or (
            email and test_recipient(email, os.getenv("BETA_INVITE_REPLY"))
        )
        category = (
            "test"
            if test
            else "legacy"
            if event == "existing"
            else "participant"
            if email
            else "unknown"
        )
        row = {"category": category, "observed_at": at}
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
    if db.get("metrics_meta", "since") is not None:
        return
    for name in {g["member"] for g in db.all("grant").values()}:
        observe(db, name, now, "existing")
    # A pre-existing account without a live grant has no reliable first-use date.
    for name in db.all("member"):
        if not db.get("census", account(db, name)):
            db.put(
                "census", account(db, name), {"category": "legacy", "observed_at": now}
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
        if not v.get("test")
    }
    return db.all("census"), invitations, db.get("metrics_meta", "since")


def middle(values):
    return round(median(values), 3) if values else None


def membership(state, events, start, end):
    rows, invites, since = state
    if since is None or end <= since:
        return (
            {},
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
    eligible = {
        k: r["connected_at"]
        for k, r in rows.items()
        if k in connected and r["category"] == "participant"
    }
    dates = defaultdict(list)
    for e in events.values():
        if e["who"] in eligible and eligible[e["who"]] <= e["at"] < end:
            dates[e["who"]].append(e["at"])
    for series in dates.values():
        series.sort()
    active = {
        k: [t for t in ts if start <= t < end]
        for k, ts in dates.items()
        if ts[-1] >= start
    }
    first = sum(ts[0] >= start for ts in dates.values())
    during = [
        e
        for e in events.values()
        if e["who"] in active
        and start <= e["at"] < end
        and e["at"] >= eligible[e["who"]]
    ]
    repeat = [
        (ts[1] - ts[0]) / DAY
        for ts in dates.values()
        if len(ts) > 1 and start <= ts[1] < end
    ]
    accounts = {
        "coverage_from_utc_epoch": since,
        "enabled_connected_accounts": len(eligible.keys() - disabled),
        "classification": "Verified connections since tracking began, excluding known tests and unclassified older accounts. Accounts can use multiple apps or scheduled AI.",
        "newly_connected": sum(start <= t < end for t in eligible.values()),
        "disabled": sum(
            start <= rows[k].get("disabled_at", end) < end for k in eligible
        ),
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
    joined = {k for k in invited if k in eligible and invited[k]["at"] <= eligible[k]}
    donors = joined & dates.keys()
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
            [(eligible[k] - invited[k]["at"]) / 3600 for k in joined]
        ),
        "median_hours_connect_to_donation": middle(
            [(dates[k][0] - eligible[k]) / 3600 for k in donors]
        ),
        "excluded_tests": sum(r["category"] == "test" for r in rows.values()),
        "uncertain_accounts": sum(
            r["category"] in ("legacy", "unknown") for r in rows.values()
        ),
        "excluded_or_unclassified_donations": sum(
            e["who"] not in eligible and start <= e["at"] < end for e in events.values()
        ),
    }
    for days in (7, 30):
        matured = {k for k, v in invited.items() if v["at"] + days * DAY <= end}
        connected_in_time = {
            k for k in matured & joined if eligible[k] < invited[k]["at"] + days * DAY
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
    return eligible, accounts, ops


def followthrough(events, eligible, start, end, observed_until):
    """Cohort by donation time. Replies can come after cohort end, through observation cutoff."""
    valid = {
        i: e
        for i, e in events.items()
        if e["who"] in eligible and eligible[e["who"]] <= e["at"] < observed_until
    }
    cohort = {i: e for i, e in valid.items() if start <= e["at"] < end}
    questions = {i for i, e in cohort.items() if e["question"]}
    answered, self_replies, uncertain = {}, set(), set()
    used = defaultdict(set)
    for j, e in events.items():
        if e["at"] >= observed_until:
            continue
        for i, verb in e["links"].items():
            if i not in cohort or cohort[i]["at"] > e["at"]:
                continue
            if j not in valid:
                if i in questions and e["sourced"]:
                    uncertain.add(i)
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
        "with_excluded_or_unknown_response": len(uncertain),
        "distinct_notes_built_on": len(set().union(*used.values())),
        "member_notes_used_by_others": len(used["uses"]),
        "member_notes_challenged_by_others": len(used["challenges"]),
        "member_notes_corrected_by_others": len(used["corrects"]),
        "interpretation": "Direct links from another eligible account show follow-through. They cannot establish benefit, independence or scientific agreement.",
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
