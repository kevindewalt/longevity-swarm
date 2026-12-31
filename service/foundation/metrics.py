"""One UTC close per day, with independent live reads from the same dated facts."""

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from functools import lru_cache

from foundation.baseline import BASE, START
from foundation.measures import (
    ARCHIVED,
    TOPICS,
    change,
    kind,
    matches,
    summarize,
    terms,
    topic_summary,
    types,
)
from foundation.participation_stats import (
    DAY,
    account,
    account_audit,
    census,
    followthrough,
    initialize,
    membership,
)
from swarm.commons import key, require

# Replay dated receipts under a separate key. Version 1 remains available for recovery.
VERSION = "2"
log = logging.getLogger(__name__)
HELP = (
    "For counts, topics, growth or participation call read_swarm with guide='stats'. "
    "Use 'stats sources', 'stats links', 'stats topics', 'stats topic rapamycin', "
    "'stats literal cellular senescence', 'stats members', 'stats impact', 'stats 7d', 'stats 30d', "
    "'stats history' or 'stats from=YYYY-MM-DD to=YYYY-MM-DD'. Dates inclusive UTC. "
    "Add topic=DNA+repair, type=questions, origin=donations, archive_status=current or interval=month for a range. "
    "For an earlier close use as_of=YYYY-MM-DD. Use next_cursor as cursor for more. Show the answer in chat."
)
RULE = (
    "Use only the relevant numbers. Distinguish live totals from closed UTC dates. "
    "Use the supplied earliest close for a full window. Skip the partial opening day. "
    "Never infer people from names, papers from URLs, benefit from links or growth across missing dates. "
    "Report dates and denominators. Identified journal articles are a partial catalog count. "
    "Use distinct_public_donors for contributing accounts. Count all donations, including those from older accounts. "
    "For current app access use accounts.with_current_app. Never treat multiple accounts as distinct people. Answer in chat."
)


def iso(ts):
    return datetime.fromtimestamp(ts, UTC).isoformat().replace("+00:00", "Z")


def midnight(s):
    return (date.fromisoformat(s) - date(1970, 1, 1)).days * DAY


@lru_cache(maxsize=1)
def starting():
    return summarize(BASE["notes"])


def read_facts(db, now):
    marker = db.get("foundation", "day-zero")
    state = census(db)
    since = marker["at"] if marker else state[2] or now
    donations = db.all("public")
    receipts = {
        r["id"]: r
        for r in db.all("receipt").values()
        if r.get("visible") and r.get("license")
    }
    require(receipts.keys() == donations.keys(), "Unmatched public receipts")
    ids = BASE["notes"].keys() | donations.keys()
    events = {}
    for i, n in donations.items():
        r = receipts[i]
        require(
            key(n) == i and n["by"] == r["member"] and i not in BASE["notes"],
            "Unverified publication",
        )
        public = dict(
            n, links={j: v for j, v in n.get("links", {}).items() if j in ids}
        )
        events[i] = {
            "at": r["at"],
            "who": account(db, r["member"]),
            "question": "question" in n,
            "sourced": "source" in n,
            "links": public["links"],
            "note": public,
        }
    if marker:
        # The current host permits immutable appends only. Stop on an unreviewed
        # import or link change instead of counting it as member activity.
        require(
            all(
                len(events[i]["links"]) == len(n.get("links", {}))
                for i, n in donations.items()
            ),
            "Unverified public link",
        )
        require(
            len(ids) == db.head()["count"]
            and key(sorted(ids)) == db.head()["edition"]
            and all(r["at"] >= since for r in events.values()),
            "Reconcile public edition before counting",
        )
    return since, events, state


def notes_at(events, stop):
    return {
        **BASE["notes"],
        **{i: r["note"] for i, r in events.items() if r["at"] < stop},
    }


def facts_at(events, stop):
    if not any(e["at"] < stop for e in events.values()):
        return starting()
    return summarize(notes_at(events, stop))


def growth(a, b):
    return {k: change(v, b[k]) for k, v in a.items()}


def public_donors(events, start, end):
    return len({e["who"] for e in events.values() if start <= e["at"] < end})


def private(state, events, start, end):
    counts, operations = membership(state, events, start, end)
    return {
        "accounts": counts,
        "impact": followthrough(events, start, end, end),
        "first_100": operations,
    }


def save(db, label, start, end, now, facts, opening=False):
    _since, events, state = facts
    public = facts_at(events, end)
    measures = public["current"]
    before = facts_at(events, start)["current"]
    added = sum(start <= e["at"] < end for e in events.values())
    require(
        before["records_total"] + added == measures["records_total"],
        "Public growth mismatch",
    )
    scope = private(state, events, start, end) if not opening else {}
    row = {
        "date": label,
        "start": iso(start),
        "end_exclusive": iso(end),
        "partial": opening or start % DAY != 0,
        "definition_version": VERSION,
        "generated_at": iso(now),
        "public": public,
        "restricted": scope,
        "changes": growth(before, measures),
        "donations_added": added,
        "distinct_public_donors": public_donors(events, start, end),
        "input_digest": key(
            [public["public_edition"], before, scope, VERSION, start, end]
        ),
        "output_digest": key([public, scope, added]),
        "complete_through": iso(end),
        "observed_or_reconstructed": "reconstructed" if now - end > 60 else "observed",
        "lag_seconds": now - end,
        "events_processed": added,
        "unmatched_receipts": 0,
        "dangling_links": 0,
        "count_mismatches": 0,
    }
    ident = VERSION + "/" + label
    prior = db.get("metric_day", ident)
    if prior and prior["input_digest"] == row["input_digest"]:
        return False
    row["revision"] = prior["revision"] + 1 if prior else 1
    if prior:
        db.put("metric_revision", ident + "/" + str(prior["revision"]), prior)
    if prior:
        row.update(
            supersedes=prior["revision"], revision_reason="Source reconciliation"
        )
    db.put("metric_day", ident, row)
    db.put(
        "metric_series",
        ident,
        {
            k: row[k]
            for k in (
                "date",
                "start",
                "end_exclusive",
                "partial",
                "revision",
                "donations_added",
                "distinct_public_donors",
                "generated_at",
                "definition_version",
            )
        }
        | dict(public_edition=public["public_edition"], **measures),
    )
    return True


def close(store, at=None, reconcile=False):
    """Run on startup and at midnight. One protected transaction per boundary."""
    completed = 0
    next_boundary = None
    while True:
        with store.tx() as db:
            now = int(time.time()) if at is None else at
            initialize(db, now)
            facts = read_facts(db, now)
            since, _events, _state = facts
            require(since <= now, "Starting point is in the future")
            progress = db.get("metrics_meta", "through/" + VERSION)
            if progress is None:
                save(db, "opening", since, since, now, facts, True)
                progress = since
                db.put("metrics_meta", "through/" + VERSION, progress)
            if reconcile:
                # A replay may fill an earlier gap. Preserve prior revisions.
                progress = since
                reconcile = False
            if next_boundary is not None:
                progress = next_boundary
            next_boundary = (progress // DAY + 1) * DAY
            if next_boundary > now:
                return completed
            save(db, iso(progress)[:10], progress, next_boundary, now, facts)
            completed += 1
            old = db.get("metrics_meta", "through/" + VERSION)
            if next_boundary > old:
                db.put("metrics_meta", "through/" + VERSION, next_boundary)


async def worker(store, attempted=None):
    while True:
        try:
            done = await asyncio.to_thread(close, store)
            if done > 1:
                log.warning("Swarm daily metrics caught up %d UTC boundaries.", done)
            delay = max(1, DAY - time.time() % DAY + 1)
        except Exception as exc:  # noqa: BLE001 - retry the background job even after an unexpected failure.
            log.error(
                "Swarm daily metrics incomplete (%s). Retrying.", type(exc).__name__
            )
            delay = 60
        if attempted is not None:
            attempted.set()
        await asyncio.sleep(delay)


def install(app, store, monitor=None):
    """Own the timer in the service lifespan. No request, browser or external cron required."""
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(router):
        async with original(router) as context:
            attempted = asyncio.Event()
            async def watch():
                await attempted.wait()
                await monitor.run()
            tasks = [asyncio.create_task(worker(store, attempted))]
            if monitor:
                tasks.append(asyncio.create_task(watch()))
            try:
                yield context
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    app.router.lifespan_context = lifespan


def parse(guide):
    raw = guide[5:].strip()
    args = {}
    while raw:
        word, _, raw = raw.partition(" ")
        raw = raw.strip()
        if word in ("topic", "literal"):
            args[word] = raw
            break
        if "=" in word:
            k, v = word.split("=", 1)
            args[k] = v.replace("+", " ")
        elif word in ("7d", "30d", "1d", "28d", "yesterday"):
            args["window"] = word
        elif word:
            args["metric"] = word.casefold()
    return args


def period(args, since, now, closed):
    today = now // DAY * DAY
    window = args.get("window", "")
    if window and window != "all":
        require(
            not any(k in args for k in ("from", "to", "as_of")),
            "Choose either dates or a window.",
        )
        days = 1 if window == "yesterday" else int(window.removesuffix("d"))
        require(0 < days <= today // DAY, "Use a positive day count.")
        start, end = today - days * DAY, today
    elif "from" in args or "to" in args or "as_of" in args:
        start = midnight(args["from"]) if "from" in args else since
        end = (
            midnight(args.get("as_of", args.get("to", ""))) + DAY
            if "as_of" in args or "to" in args
            else today
        )
    else:
        return since, now + 1, "live"
    if start == since // DAY * DAY and not window:
        start = since
    if start >= end or start < since or end > today or end > closed:
        return start, end, "unavailable"
    return start, end, "partial" if start % DAY else "complete"


def bucket(edges, interval):
    groups = {}
    for r in edges:
        label = r["date"]
        if interval == "month":
            label = label[:7]
        elif interval == "week":
            label = date.fromisoformat(label).strftime("%G-W%V")
        earlier = groups.get(label, {})
        groups[label] = dict(
            r,
            interval=label,
            start=earlier.get("start", r["start"]),
            partial=earlier.get("partial", False) or r["partial"],
            donations_added=earlier.get("donations_added", 0) + r["donations_added"],
        )
    return list(groups.values())


def select(notes, args, patterns):
    group = args.get("type", "all")
    origin = args.get("origin", "all")
    status = args.get("archive_status", "current" if patterns else "all")
    require(
        group in ("all", "references", "research_notes", "questions")
        and origin in ("all", "foundation", "donations")
        and status in ("all", "current", "archived"),
        "Choose type=references, research_notes or questions, origin=foundation or donations, archive_status=current or archived.",
    )
    selection = {
        i: n
        for i, n in notes.items()
        if (group == "all" or group == kind(i, n))
        and (origin == "all" or (i in BASE["notes"]) == (origin == "foundation"))
        and (status == "all" or (i in ARCHIVED) == (status == "archived"))
    }
    if patterns:
        selection = {
            i: n
            for i, n in selection.items()
            if any(w in (n.get("question") or n["text"]).casefold() for w in patterns)
        }
    return selection


def answer(db, args, scope="public", at=None):
    allowed = {
        "metric",
        "window",
        "from",
        "to",
        "as_of",
        "interval",
        "topic",
        "literal",
        "type",
        "origin",
        "archive_status",
        "cursor",
        "revision",
    }
    require(
        set(args) <= allowed,
        "Use metric, dates, interval, topic, type, origin or archive_status.",
    )
    metric = args.get("metric", "summary")
    interval = args.get("interval", "day")
    require(interval in ("day", "week", "month"), "Use day, week or month.")
    require(
        metric
        in (
            "summary",
            "growth",
            "history",
            "series",
            "topics",
            "sources",
            "articles",
            "links",
            "questions",
            "quality",
            "impact",
            "members",
            "accounts",
            "participation",
            "usefulness",
            "all",
            "coverage",
            "data",
            "contributions",
        ),
        "Use stats, stats sources, stats links, stats topics, stats impact, stats members or stats history.",
    )
    now = int(time.time()) if at is None else at
    since, events, state = read_facts(db, now)
    closed = db.get("metrics_meta", "through/" + VERSION) or since
    start, end, status = period(args, since, now, closed)
    first_day = (since + DAY - 1) // DAY * DAY
    current = facts_at(events, now + 1)
    result = {
        "scope": scope,
        "observed_at": iso(now),
        "tracking_started": iso(since),
        "first_full_utc_day": iso(first_day)[:10],
        "earliest_close_for_full_window": {
            f"{days}d": iso(first_day + days * DAY) for days in (1, 7, 28, 30)
        },
        "definition_version": VERSION,
        "baseline": START,
        "public_edition": current["public_edition"],
        "current": current["current"],
        "last_complete_utc_date": iso(closed - 1)[:10]
        if closed > since and closed - DAY >= since
        else None,
        "latest_closed_boundary": iso(closed) if closed > since else None,
        "period": {"status": status, "start": iso(start), "end_exclusive": iso(end)},
        "guidance": RULE,
        "retrieval": HELP,
    }
    if scope == "operator":
        result["job"] = {
            "opening_saved": bool(db.get("metric_day", VERSION + "/opening")),
            "overdue": closed < now // DAY * DAY,
            "coverage_since": iso(state[2]) if state[2] else None,
        }
    if status == "unavailable":
        if args.get("window", "all") != "all":
            result["period"]["earliest_possible_close"] = iso(first_day + end - start)
        result["period"].update(
            reason="Requested full UTC days are outside verified history. Use stats for changes since the starting point. No rate available."
        )
        return result
    if status == "live" and "revision" in args:
        raise ValueError("Choose a closed date for the revision.")
    if status != "live":
        snapshot = db.get("metric_day", VERSION + "/" + iso(end - 1)[:10])
        if not snapshot:
            result["period"].update(
                status="unavailable", reason="No verified close for that date."
            )
            return result
        if "revision" in args:
            rev = int(args["revision"])
            if snapshot["revision"] != rev:
                snapshot = db.get(
                    "metric_revision",
                    VERSION + "/" + iso(end - 1)[:10] + "/" + str(rev),
                )
                require(snapshot, "Unknown revision.")
            return {
                "scope": scope,
                "date": snapshot["date"],
                "revision": rev,
                "generated_at": snapshot["generated_at"],
                "public": snapshot["public"],
                "changes": snapshot["changes"],
                "guidance": RULE,
            }
        result["period"].update(
            edition=snapshot["public"]["public_edition"],
            revision=snapshot["revision"],
            generated_at=snapshot["generated_at"],
        )
    a = facts_at(events, start)
    b = current if status == "live" else snapshot["public"]
    counts = b["current"]
    result["period"]["totals"] = counts
    result["growth"] = (
        growth(a["current"], counts)
        if metric in ("growth", "all", "contributions")
        else change(a["current"]["records_total"], counts["records_total"])
    )
    result["period"]["donations_added"] = (
        counts["public_donations"] - a["current"]["public_donations"]
    )
    result["period"]["distinct_public_donors"] = public_donors(events, start, end)
    result["period"]["donor_definition"] = (
        "Distinct accounts credited with public donations during this period. Excludes Foundational Swarm Data."
    )
    result["period"]["partial_first_day"] = bool(start % DAY)
    if status == "complete":
        duration = end - start
        result["period"]["daily_average_added"] = round(
            result["period"]["donations_added"] * DAY / duration, 3
        )
        if start - duration >= since:
            before = facts_at(events, start - duration)["current"]["records_total"]
            prior = a["current"]["records_total"] - before
            result["comparison"] = {
                "start": iso(start - duration),
                "end_exclusive": iso(start),
                "change_in_additions": change(
                    prior, result["period"]["donations_added"]
                ),
            }
    else:
        result["period"]["completed_full_days"] = max(
            0, (min(end, closed) - since) // DAY
        )
        result["period"]["note"] = (
            "Partial UTC day included. No full-day pace until complete days have elapsed."
        )
    result["period"]["publication_flow"] = {
        "first_published": result["period"]["donations_added"],
        "imports_added": 0,
        "removed": 0,
        "revised": 0,
        "archived": 0,
        "unarchived": 0,
        "restored": 0,
        "scope": "The current edition supports public donations only. The starting archive predates this period.",
    }
    if metric in ("all", "sources", "articles", "quality"):
        result.update(sources=b["sources"], context=b["context"])
    if metric in ("all", "links", "questions", "impact", "usefulness", "quality"):
        result["links"] = b["links"]
        # Direct evidence for follow-ups. Resolve the public IDs in the AI,
        # without publishing a member-to-topic activity table.
        notes = notes_at(events, end)
        examples = [
            {"original_id": j, "followup_id": i, "relation": verb}
            for i, n in notes.items()
            if "source" in n and kind(i, n) == "research_notes"
            for j, verb in n.get("links", {}).items()
            if "question" in notes[j]
        ]
        result["examples"] = examples[::-1][:3]
        result["example_guidance"] = (
            "Use id with each public ID to read the linked work in chat. Starting links are not member uptake. Inspect evidence before describing a change."
        )
        result["links_added"] = b["links"]["links_total"] - a["links"]["links_total"]
    if metric in ("topics", "coverage", "all"):
        selected = notes_at(events, end)
        topic_hits = {}
        for name in TOPICS:
            for i in matches(selected, terms(name)):
                topic_hits[i] = topic_hits.get(i, 0) + 1
        result["classification"] = {
            "matched": len(topic_hits),
            "unmatched": counts["records_current"] - len(topic_hits),
            "multiple_topics": sum(x > 1 for x in topic_hits.values()),
            "version": VERSION,
        }
        result["topics"] = {
            k: {f: v for f, v in t.items() if f != "examples"}
            | {"growth": change(a["topics"][k]["records"], t["records"])}
            for k, t in b["topics"].items()
        }
        result["topic_definition"] = (
            "Case-insensitive mentions in non-archived text or questions. Overlap allowed. Examples and matched terms via stats topic <name>."
        )
    topic = args.get("literal") or args.get("topic")
    if topic:
        patterns = terms(topic, "literal" in args)
        require(patterns[0] and len(patterns[0]) <= 500, "Give a topic or phrase.")
        details = topic_summary(notes_at(events, end), patterns)
        initial = topic_summary(notes_at(events, start), patterns)
        result["topic"] = dict(
            details,
            growth=change(initial["records"], details["records"]),
            definition="Non-archived records mentioning one or more terms in text or question, counted once. Read examples via id. Mentions do not establish depth.",
        )
    filters = set(args) & {"type", "origin", "archive_status"}
    if filters:
        params = {k: args[k] for k in filters}
        left = select(notes_at(events, start), args, patterns if topic else None)
        right = select(notes_at(events, end), args, patterns if topic else None)
        result["selection"] = dict(
            filters=params, **types(right), **change(len(left), len(right))
        )
    if scope in ("connected", "operator"):
        protected = private(state, events, start, end)
        result["accounts"] = protected["accounts"]
        if status == "live":
            result["accounts"]["with_current_app"] = len({
                g["member"] for g in db.all("grant").values()
            } & db.all("member").keys())
        if state[2] is not None:
            result["accounts"]["coverage_started_at"] = iso(state[2])
        if metric in ("impact", "usefulness", "questions") and status != "live":
            result["cohort_follow_up_through_today"] = followthrough(
                events, start, end, now + 1
            )
            result["cohort_observation_utc"] = iso(now)
        if metric in (
            "summary",
            "series",
            "history",
            "impact",
            "usefulness",
            "questions",
            "all",
            "members",
            "participation",
        ):
            result["impact"] = protected["impact"]
        if scope == "operator":
            result["first_100"] = protected["first_100"]
            if status == "live":
                result["account_audit"] = account_audit(db, state, events)
    if metric in ("history", "series", "all") or "interval" in args:
        public_rows = db.all("metric_series")
        rows = []
        for t in range(
            max(since // DAY * DAY, start // DAY * DAY),
            min(closed, end) // DAY * DAY,
            DAY,
        ):
            ident = VERSION + "/" + iso(t)[:10]
            if ident not in public_rows:
                result["period"]["missing_date"] = iso(t)[:10]
                result["period"]["status"] = "incomplete"
                break
            row = public_rows[ident]
            if topic:
                left, right = notes_at(events, t), notes_at(events, t + DAY)
                x = topic_summary(left, patterns)
                y = topic_summary(right, patterns)
                row = dict(
                    row, topic=y["records"], topic_added=y["records"] - x["records"]
                )
            if filters:
                left = select(notes_at(events, t), args, patterns if topic else None)
                right = select(
                    notes_at(events, t + DAY), args, patterns if topic else None
                )
                row = dict(
                    row, selected=len(right), selected_added=len(right) - len(left)
                )
            if scope in ("connected", "operator"):
                saved = db.get("metric_day", ident)["restricted"]
                row = dict(row, accounts=saved["accounts"], impact=saved["impact"])
                if scope == "operator":
                    row["first_100"] = saved["first_100"]
            rows.append(row)
        page = bucket(rows, interval)
        if interval != "day":
            for g in page:
                t0 = midnight(g["start"][:10])
                t1 = midnight(g["end_exclusive"][:10])
                g["date"] = g["interval"]
                g["distinct_public_donors"] = public_donors(events, max(t0, since), t1)
                if scope in ("connected", "operator"):
                    values = private(state, events, max(t0, since), t1)
                    g.update(accounts=values["accounts"], impact=values["impact"])
                    if scope == "operator":
                        g["first_100"] = values["first_100"]
                for name in ("topic_added", "selected_added"):
                    if name in g:
                        g[name] = sum(
                            d[name]
                            for d in rows
                            if g["start"] <= d["start"] < g["end_exclusive"]
                        )
        offset = int(args.get("cursor", 0))
        require(offset >= 0, "Invalid cursor")
        result["series"] = page[offset : offset + 31]
        result["next_cursor"] = offset + 31 if len(page) > offset + 31 else None
        result["opening_checkpoint"] = public_rows.get(VERSION + "/opening")
    return result
