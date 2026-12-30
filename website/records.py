"""Read-only views of public linked notes. No inferred owners, votes or verdicts."""
import hashlib
import html
import json
from pathlib import Path
from urllib.parse import urlsplit

# Compatibility for previously shared URLs only.
BOOKMARKS = {
    "cyclarity": "4cb8e0dbce3494a45d0d1adec9e44fc0de5d988e1b3e9adff287328a8396a09b",
    "revel": "cd3843f7b1fc98e113bf3e75e017c85420ead6badca4b537dfe7cc46d89f014e",
}


def key(value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def load():
    return json.loads((Path(__file__).parent / "www/notes.json").read_text())["notes"]


def roots(notes):
    return [i for i, n in notes.items() if "question" in n and not n.get("links")]


def connected(notes, root):
    adjacent = {i: set() for i in notes}
    for i, note in notes.items():
        for ref in note.get("links", {}):
            adjacent[ref].add(i)
            adjacent[i].add(ref)
    pending, seen = [root], set()
    while pending:
        i = pending.pop()
        if i not in seen:
            seen.add(i)
            pending.extend(adjacent[i])
    return {i: n for i, n in notes.items() if i in seen}


def bundle(notes):
    return {"edition": key(sorted(notes)), "notes": notes}


def research(notes):
    # Older readers expect topics with source locators. Derive them, never edit twice.
    old = {v: k for k, v in BOOKMARKS.items()}
    topics = {}
    for root in roots(notes):
        question = notes[root]["question"]
        sources = [{"id": i, "finding": n.get("text") or n.get("question"),
                    "report": urlsplit(n["source"]).hostname, "url": n["source"],
                    "location": n["where"]} for i, n in connected(notes, root).items() if "source" in n]
        topics[old.get(root, root)] = {"id": root, "question": question, "sources": sources}
    return {"topics": topics, "record": "/notes.json"}


def index(notes):
    rows = []
    for root in roots(notes):
        group = connected(notes, root)
        cited = [n for n in group.values() if "source" in n and "text" in n]
        questions = [n["question"] for i, n in group.items() if i != root and "question" in n]
        # A preview quotes a note. Never select a side of a dispute as the answer.
        disputed = any(r in ("challenges", "corrects") for n in group.values() for r in n.get("links", {}).values())
        excerpt = ""
        if cited and not disputed:
            excerpt = f'<span class="small">{html.escape(cited[0]["text"])}</span>'
        elif disputed:
            excerpt = '<span class="small">Read the different interpretations</span>'
        follow = ""
        if questions:
            follow = f'<span class="pending"><b>Follow-up</b>{html.escape(questions[0])}</span>'
        rows.append(f'<a class="question-row" href="/research/{root}">'
                    f'<span><strong>{html.escape(notes[root]["question"])}</strong>{excerpt}</span>'
                    f'{follow}<span aria-hidden="true" class="go">→</span></a>')
    return "".join(rows)


def detail(notes, root):
    group = connected(notes, root)
    rows = []
    positions = {i: pos for pos,i in enumerate((k for k in group if k != root),1)}
    for i, n in group.items():
        if i == root:
            continue
        question = "question" in n
        tag = "h2" if question else "p"
        cls = "finding unresolved" if question else "finding"
        parts = [f'<div id="n-{i}" class="{cls}" data-position="{positions[i]}">']
        for ref, relation in n.get("links", {}).items():
            if relation == "uses" and (ref == root or positions[ref] + 1 == positions[i]):
                continue
            verb = {"uses": "Based on", "challenges": "Challenges", "corrects": "Proposed correction to"}[relation]
            name = "the question" if ref == root else "note " + str(positions[ref])
            parts.append(f'<small><a href="#n-{ref}">{verb} {name}</a></small>')
        parts.append(f'<{tag}>{html.escape(n["question"] if question else n["text"])}</{tag}>')
        if "source" in n:
            parts.append(f'<a href="{html.escape(n["source"])}">{html.escape(n["where"])} ↗</a>')
        if question:
            parts.append(f'<button type="button" class="follow" hidden data-note="{i}">Copy follow-up with notes</button>')
        for field in ("by", "ties"):
            if n.get(field):
                parts.append(f'<small>{html.escape(n[field])}</small>')
        rows.append("".join(parts)+"</div>")
    if not rows:
        rows.append("<p>No notes yet.</p>")
    citations = {n["source"] for n in group.values() if "source" in n}
    for other in roots(notes):
        if other not in group and any(n.get("source") in citations for n in connected(notes,other).values()):
            rows.append(f'<p class="related">Cites the same source<br><a href="/research/{other}">{html.escape(notes[other]["question"])}</a></p>')
    return {"question": html.escape(group[root]["question"]), "key": root,
            "research": html.escape(json.dumps(bundle(group), ensure_ascii=False)),
            "findings": "".join(rows)}
