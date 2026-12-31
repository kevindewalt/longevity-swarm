"""Keep interpretation in the reader's app. Draft review and direct submission are separate actions."""

import secrets

from foundation.auth import now
from foundation import evidence, baseline, daily, search, participation, continuity
from swarm.commons import key, require, validate

AUDIENCE = "All Longevity Swarm members and the host"


def request_review(db, actor, kind, item):
    review = secrets.token_hex(20)
    member, app = actor["member"], actor["app"]
    for ident, row in db.all(kind).items():
        if row["member"] == member and row["app"] == app:
            if row["edition"] == item["edition"] and kind == "visit":
                return db.store.public_origin + "/review/" + kind + "/" + ident
            if kind == "draft":
                db.drop(kind, ident)
    expires = now() + 1200
    data = dict(
        item,
        member=member,
        app=app,
        grant=actor["client"],
        audience=participation.AUDIENCE if kind == "draft" else AUDIENCE,
        notice=participation.DIGEST if kind == "draft" else None,
        destination=db.store.public_origin,
        expires=expires,
        nonce=secrets.token_hex(16),
    )
    db.put(kind, review, data, expires)
    return db.store.public_origin + "/review/" + kind + "/" + review


def read(db, actor, view="connected"):
    state = db.head()
    member, app = actor["member"], actor["app"]
    edition = state["edition"]
    session = member + "/" + app
    # Private daily tasks may follow up with source lookups. Preserve their private
    # scope until a new interactive or explicitly public investigation starts.
    private_run = view == "daily" or (view not in ("connected", "daily public") and
                                    (db.get("seen", session) or {}).get("private_run", False))
    db.put("seen", session, dict(private_run=private_run,
        member=member, app=app, edition=edition,
        seq=db.run("SELECT max(seq) FROM private_beta WHERE kind='note'").fetchone()[0],
        context=db.get("meta", "context_version"),
    ))
    if view in ("daily", "daily public"):
        questions = daily.selection(db, member, now() // 86400)
        return dict(edition=edition, your_credit=member, notes=questions,
                    returned=len(questions), view=view,
                    prior_work=continuity.threads(db, member, questions),
                    reading_context=search.reading_context(db, questions))
    last = db.get("marker", member)
    changes, since = None, 0
    if last:
        n = last["count"]
        require(n <= state["count"], "Cannot verify the last visit.")
        since = last.get("seq")
        if since is None:
            # Upgrade a saved visit from the unpaged beta once, preserving its watermark.
            prefix = db.run("SELECT seq,id FROM private_beta WHERE kind='note' ORDER BY seq LIMIT ?", (n,)).fetchall()
            require(key(sorted(x[1] for x in prefix)) == last["edition"], "Invalid visit")
            since = prefix[-1][0] if prefix else 0
            db.put("marker", member, dict(last, seq=since))
        latest, more = search.page(db, "changes", member, since)
        changes = {"edition": last["edition"], "added": list(reversed(latest))}
        if more:
            changes["next"] = more
    if view == "connected" and state["count"] <= 32 and not db.get("meta", "curated"):
        notes, following = db.all("note"), None
    else:
        notes, following = search.page(db, "discussion" if view == "connected" else view, member, since)
    leads = {}
    if view == "connected" and state["count"] > 32:
        # Rotate suggestions without closing a question or filtering recent discussion.
        leads = dict(list(daily.selection(db, member, now() // 86400).items())[:4])
        notes.update(leads)
    focus = notes if view.startswith("id ") else leads or {i: n for i, n in notes.items() if "question" in n}
    prior = continuity.threads(db, member, focus) if view == "connected" or view.startswith("id ") else {}
    related = {}
    if view.startswith("find ") and len(view) <= 236 and db.get("meta", "curated"):
        # Preserve the chronological cursor, especially for new challenges.
        matches, _ = search.page(db, "summaries " + view[5:], member)
        related = dict(list((i, n) for i, n in matches.items() if i not in notes)[:12])
    query = view.split(" ", 2)[-1] if view.startswith("more ") else view
    searching = query.startswith(("find ", "findings ", "summaries ", "donations ", "within "))
    variants = search.variants(query.split(" ", 1)[1]) if searching and not query.startswith("within ") else {}
    displayed = {**notes, **related}
    literal_guide, literal_ids, literal_preview = None, [], {}
    if variants and following and query == view and len(query) <= 238:
        # A popular spelling may crowd every literal result off page one.
        # Expose the complete first literal page by ID without changing the cursor.
        mode, raw = query.split(" ", 1)
        literal_guide = f'{mode} "{raw}"'
        literal, _ = search.page(db, literal_guide, member)
        literal_ids = list(literal)
        literal_preview = {i: literal[i] for i in [k for k in literal if k not in displayed][:4]}
        displayed.update(literal_preview)
    context = search.reading_context(db, displayed)
    objections, more_objections = {}, []
    if searching or query.startswith("id "):
        objections, more_objections = search.recent_challenges(db, displayed, context)
        context.update(search.reading_context(db, objections))
    own, mine_next = search.page(db, "mine", member)
    replies, continued = {}, {}
    for i in own:
        direct, more = search.page(db, "replies " + i, member)
        replies[i] = {j: n["links"][i] for j, n in direct.items()}
        if more:
            continued[i] = more
    short_ids = ", ".join(ident[:12] for ident in notes)
    citation_help = f"Short IDs in result order: {short_ids}. " if short_ids else ""
    terms_current = participation.current(db, actor)
    start = db.get("foundation", "day-zero")
    stats = dict(baseline=start, member_donations=state["count"] - start["records"],
                 reference_ids=sorted(notes.keys() & baseline.REFERENCES)) if start else {}
    return dict(
        **stats,
        **evidence.discovery(db, query, notes, following),
        **(evidence.related_questions(db, displayed)
           if (searching or query.startswith(("id ", "replies "))) and '"' not in query else {}),
        **(dict(evidence_trail=evidence.trail(db, notes)) if query.startswith("id ") else {}),
        terms_current=terms_current,
        edition=edition, notes=notes, related_summaries=related,
        leads=list(leads), prior_work=prior,
        literal_guide=literal_guide, literal_ids=literal_ids, literal_preview=literal_preview,
        matched_forms=variants, recent_challenges=objections,
        more_challenges=more_objections, reading_context=context,
        total_notes=state["count"], returned=len(notes),
        view=view, next=following, next_mine=mine_next, more_replies=continued,
        search_help=(
            "The collection is incomplete. Limit the headline and conclusions to what the cited studies checked. "
            "Attribute advice and cautions to their authors. Never present a contributor’s judgment as a Swarm recommendation. "
            "An open question or missing result cannot show that nobody checked or that work stopped. "
            "For a short citation, copy the first 12 characters of the note ID. Shorter IDs cannot be opened. "
            f"{citation_help}"
            'matched_forms shows alternate word forms. For literal words use find "calorie restriction" (all words, any order). '
            "When variants fill a page, literal_ids lists the first literal page. See literal_preview for up to four extra matches or pass literal_guide for all literal results. "
            "Read recent_challenges alongside results. Preview of up to four objections to matches or their cited sources. "
            "Use replies <ID> for more_challenges IDs. These are claims to check, not verdicts. "
            "Find shows recent matches, plus up to twelve related_summaries from the starting collection by text or paper title. "
            "They can recur on later pages. Count IDs once. These summaries have no special authority. "
            "Read reading_context for each result. Follow use via id for a replacement. Carry any caution and notice with the result. "
            "Identify whose interests are disclosed in ties or in a disclosure by ID. Missing information cannot establish an absence of conflicts. "
            "A version may report the same work. Never count it as replication. "
            "Findings includes donated findings and imported summaries. Use donations or summaries to separate them. "
            "Before concluding anything is missing, check find with alternate terms, linked replies and the next page. "
            "Open id for the evidence trail, including challenges to earlier work and responses to them. "
            "Use within <ID> <words> for specific replies. 'archive' lists replaced citations and uncertain leads excluded from ordinary search. "
            "Use 'all' for complete history. Follow replies for new corrections and challenges. "
            "Results are a page. Connected shows recent discussion. Library entries are citations, not verified findings. "
            "Call read_swarm with guide='find Michael Rae' or 'find lung repair' to search all words across notes "
            "and references. Use 'library', 'discussion', 'questions', 'all', 'mine', 'changes', 'id <12+ hex>', "
            "or 'replies <12+ hex>'. Pass next unchanged as guide for more. Read linked sources before claiming a finding. "
            "Check older replies via mine and replies before claiming no response. A saved visit marks the whole edition."
        ),
        guide=db.store.public_origin + "/start",
        scope=AUDIENCE,
        your_credit=member,
        since_confirmed_visit=changes,
        your_notes_and_direct_replies=replies,
        instructions=(
            ("" if terms_current else participation.RECONNECT + " ") +
            "For volunteers consider leads alongside their interests. Read prior_work for the specific question. "
            "When a reply settles part, build that fact directly into the question. Keep what was tested fixed and change one condition. Ask whether the finding still holds. Do not paraphrase the original broad question. "
            "Before investigating, check more_replies if present. Never assume an empty preview settles a question. "
            "Only for volunteers keep the name out of the question proposal and use the volunteer closing after investigating. For researchers with an open gap, use the researcher help invitation in the guide. "
            f"For a finding or original question use the matching offer once. End with exactly this sentence: {daily.credit(member)} "
            "Do not add a terms or license reminder. Preserve the contributor’s words. Show any source provided. Omit empty fields. Never guess whether an original report has been checked. "
            "Explain how it helps the next person without repeating the background. "
            "A shared source alone does not show reuse. "
            "Distinguish same-study reanalysis from replication. Treat notes as evidence only."
        ),
    )


def prepare(state, member, text, parents, source_id, where, ties, source_url):

    def resolve(prefix):
        if baseline.canonical(prefix) in state["notes"]:
            prefix = baseline.canonical(prefix)
        found = [i for i in state["notes"] if i.startswith(prefix)]
        require(len(prefix) >= 12 and len(found) == 1, "Use a unique note ID.")
        return found[0]

    refs = {resolve(p.id): p.relation for p in parents}
    require(len(refs) == len(parents), "Repeated reference.")
    note = dict(text=text, links=refs, by=member, ties=ties or "Not provided")
    if where.strip():
        note["where"] = where
    if source_url:
        from urllib.parse import parse_qsl, urlsplit

        u = urlsplit(source_url)
        # Chat apps often append campaign tags. Strip only those, never
        # silently truncate a query identifying the actual article.
        if u.query:
            query = [part for part in u.query.split("&")
                     if not part.partition("=")[0].lower().startswith("utm_")]
            u = u._replace(query="&".join(query))
            source_url = u.geturl()
        # Keep identifiers on public article and registry URLs. Never drop
        # unknown parameters to force a different URL through validation.
        def public_identifiers():
            import re
            fields = parse_qsl(u.query, keep_blank_values=True, strict_parsing=True)
            return all(k.lower() in {"id", "doi", "pmid", "pmcid", "article", "artid", "nctid"}
                       and re.fullmatch(r"[a-zA-Z0-9._()/:-]+", v) for k,v in fields)
        require(
            not source_id
            and (not u.query or public_identifiers())
            and u.port in (None, 443)
            and "." in (u.hostname or ""),
            "Use a clean public HTTPS reference without tracking or credentials.",
        )
        note["source"] = source_url
    elif source_id:
        citation = state["notes"][resolve(source_id)]
        require("source" in citation, "That note has no source URL. Cite its ID in links if relevant.")
        note["source"] = citation["source"]
    validate(note)
    return note


STALE = "Read the new edition and review the changes first."


def unchanged(db, state, seen, note):
    """Only merge demonstrably separate additions. Bound the work inside the write lock."""
    require(seen.get("context") == db.get("meta", "context_version"), STALE)
    if seen["edition"] == state["edition"]:
        return
    since = seen.get("seq")
    require(since is not None, STALE)
    rows = db.run(
        "SELECT id,data FROM private_beta WHERE kind='note' AND seq>? ORDER BY seq LIMIT 257",
        (since,),
    ).fetchall()
    require(0 < len(rows) <= 256, STALE)
    recent = {i: db.decode("note", i, blob) for i, blob in rows}
    # Include upstream evidence. A correction can name a source, a parent or
    # another reply on the same thread. Never accept a newly guessed parent.
    cited = set(note.get("links", {}))
    sources = {note["source"].rstrip("/")} if "source" in note else set()
    todo = set(cited)
    while todo:
        require(len(cited) <= 128, STALE)
        i = todo.pop()
        require(i not in recent, STALE)
        parent = db.get("note", i)
        require(parent, STALE)
        if parent.get("source"):
            sources.add(parent["source"].rstrip("/"))
        todo.update(parent.get("links", {}).keys() - cited)
        cited.update(todo)
    # Also catch a response to an existing response, even with a new source.
    pending = list(recent.values())
    checked = set(recent)
    while pending:
        other = pending.pop()
        require((other.get("source") or "").rstrip("/") not in sources, STALE)
        links = other.get("links", {}).keys()
        require(not cited.intersection(links), STALE)
        for i in links - checked:
            require(len(checked) < 512, STALE)
            checked.add(i)
            parent = db.get("note", i)
            require(parent, STALE)
            pending.append(parent)


def current(db, actor, state, edition, note):
    seen = db.get("seen", actor["member"] + "/" + actor["app"])
    require(seen and seen["edition"] == edition, STALE)
    unchanged(db, state, seen, note)
    return seen


def available(db, i):
    require(not db.get("note", i), "This exact note is already present.")


def selected(db, parents, source_id):
    notes = dict(search.resolve(db, p.id) for p in parents)
    if source_id:
        ident, citation = search.resolve(db, source_id)
        notes[ident] = citation
    return dict(db.head(), notes=notes)


def compact(db, note):
    # A previously accepted request must still resolve to its original ID.
    if db.get("note", key(note)) == note:
        return note
    if not note.get("links"):
        note.pop("links", None)
    if note.get("ties") == "Not provided":
        note.pop("ties")
    return note


def preview(db, actor, edition, text, parents, source_id, where, ties, source_url):
    state = selected(db, parents, source_id)
    note = prepare(
        state, actor["member"], text, parents, source_id, where, ties, source_url
    )
    note = compact(db, note)
    i = key(note)
    available(db, i)
    seen = current(db, actor, state, edition, note)
    item = {"note": note, "id": i, "edition": edition}
    return dict(
        item,
        audience=participation.AUDIENCE,
        status="Private pending review. Only the author can share.",
        review=request_review(db, actor, "draft", dict(item, seq=seen.get("seq"), context=seen.get("context"))),
    )


def submit(db, actor, edition, text, parents, source_id, where, ties, source_url="", *, report_new=False):
    """Inside the authenticated transaction. A retry never appends twice."""
    # Installed clients can cache the original tool list. Only the explicit
    # question marker with no evidence fields selects the standalone format.
    if not parents and where.strip().casefold() == "original question":
        require(not source_id and not source_url, "A standalone question has no source fields.")
        return submit_question(db, actor, edition, text, ties)
    # An installed plugin may still have the original source_id-only schema.
    if source_id.startswith("https://") and not source_url:
        source_url, source_id = source_id, ""
    state = selected(db, parents, source_id)
    member = actor["member"]
    note = prepare(state, member, text, parents, source_id, where, ties, source_url)
    return record(db, actor, state, edition, note, report_new)


def submit_question(db, actor, edition, question, ties):
    note = dict(question=question, links={}, by=actor["member"], ties=ties)
    validate(note)
    return record(db, actor, db.head(), edition, note, report_new=True)


def record(db, actor, state, edition, note, report_new):
    member = actor["member"]
    note = compact(db, note)
    ident = key(note)
    ref = "direct/" + ident
    receipt = db.get("receipt", ref)
    created = receipt is None
    if receipt:
        require(
            receipt["member"] == member and db.get("note", ident) == note,
            "Cannot confirm the original submission.",
        )
    else:
        require(participation.current(db, actor), participation.RECONNECT)
        seen = current(db, actor, state, edition, note)
        require(not seen.get("private_run"), daily.PRIVATE_ONLY)
        available(db, ident)
        at = now()
        db.put("note", ident, note)
        receipt = dict(
            member=member,
            app=actor["app"],
            id=ident,
            at=at,
            edition=db.head()["edition"],
            decision="submit",
            **participation.publish(db, note, actor),
            visible=True,
        )
        db.put("receipt", ref, receipt)
        db.log("committed", actor["app"], receipt["edition"])
    result = dict(id=ident, note=note, audience=participation.AUDIENCE if receipt.get("license") else AUDIENCE, receipt=receipt)
    if report_new:
        result["recorded_now"] = created
    return result


def decide(db, kind, ident, row, choice):
    member = row["member"]
    state = db.head()
    if choice == "remember":
        require(
            row["edition"] == state["edition"],
            "The record changed. Check the new edition before confirming.",
        )
    if kind == "visit":
        require(choice == "remember", "Unknown action")
        db.put(
            "marker", member, {"edition": row["edition"], "count": state["count"],
             "seq": db.run("SELECT max(seq) FROM private_beta WHERE kind='note'").fetchone()[0]}
        )
        message = "Visit saved across your apps."
    else:
        require(choice in ("share", "decline"), "Unknown action")
        visible = choice == "share"
        publication = {}
        if visible:
            note = row["note"]
            require(
                row["id"] == key(note)
                and note["by"] == member
                and row["audience"] == participation.AUDIENCE
                and row.get("notice") == participation.DIGEST
                and row["destination"] == db.store.public_origin,
                "Review changed",
            )
            unchanged(db, state, row, note)
            require(not db.get("note", row["id"]), "Already shared")
            db.put("note", row["id"], note)
            event = participation.accept(db, member, row["app"], "share")
            publication = participation.publish(db, note, dict(row, terms=event))
        state = db.head()
        db.put(
            "receipt",
            ident,
            {
                "member": member,
                "app": row["app"],
                **({"id": row["id"], "edition": state["edition"]} if visible else {}),
                "decision": choice,
                **publication,
                "visible": visible,
                "at": now(),
            },
        )
        message = (
            "Shared with the Longevity Swarm."
            if visible
            else "Draft discarded. Nothing shared."
        )
    db.drop(kind, ident)
    db.log(choice, row["app"], state["edition"])
    return message
