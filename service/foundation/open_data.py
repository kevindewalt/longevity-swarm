"""Anonymous, read-only view of a pinned research release and explicit public donations."""
import json
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode
from starlette.responses import Response
from foundation import participation, views, portable, reference, examples
from foundation.getting_started import help_text
from swarm.commons import key, require

from foundation.baseline import BASE, REFERENCES, START, CREDIT, canonical
LICENSE = "https://creativecommons.org/licenses/by/4.0/"


FAQ = reference.document("participant-questions")
GUIDE = Path(__file__).with_name("how-it-works.txt").read_text(encoding="utf-8")


class TermsText(HTMLParser):
    """Keep the AI's terms in sync with the exact version shown on Connect."""
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in ("li", "p", "h2", "article"):
            self.parts.append("\n")

    def text(self):
        self.feed(participation.TERMS)
        self.close()
        return "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())


TERMS_TEXT = TermsText().text()


def credits(notes):
    added = len(notes.keys() - BASE["notes"].keys())
    extra = (f"Since then, {added:,} additional public donation"
             + (" has" if added == 1 else "s have") + " been recorded under Swarm names."
             if added else "There are no additional public donations yet.")
    return f"All {START['records']:,} starting records are credited to {CREDIT}. {extra}"


class Library:
    def __init__(self, store):
        self.store = store
        self.generation = -1

    def refresh(self):
        # Single service worker. Cached public reads take no database lock.
        if self.generation == self.store.public_generation:
            return
        generation = self.store.public_generation
        with self.store.tx() as db:
            donations = db.all("public")
        ids = BASE["notes"].keys() | donations.keys()
        notes = {}
        for ident, note in reversed(donations.items()):
            require(key(note) == ident, "Changed public note")
            # Never expand a donation into private parents or expose their IDs.
            notes[ident] = dict(note)
            if "links" in note:
                notes[ident]["links"] = {i:r for i,r in note["links"].items() if i in ids}
        notes.update(BASE["notes"])
        self.notes = notes
        self.index = {}
        self.replies = {}
        for ident, n in notes.items():
            self.index[ident] = " ".join([ident, *(v for v in n.values() if isinstance(v,str))]).casefold()
            for parent, relation in n.get("links", {}).items():
                self.replies.setdefault(parent, {})[ident] = relation
        self.edition = key([notes, BASE["context"]])
        references = len(REFERENCES)
        questions = sum("question" in n for n in notes.values())
        self.faq = FAQ.format(
            explain=reference.EXPLAIN, constitution=reference.IN_GUIDE["constitution"],
            origin=self.store.public_origin, total=len(notes), credit=credits(notes),
            examples=examples.render(notes, self.replies, BASE["context"]),
            references=references, questions=questions, notes=len(notes) - references - questions,
        )
        self.guide = GUIDE.format(
            **reference.IN_GUIDE, faq=self.faq, origin=self.store.public_origin, edition=self.edition,
            terms=TERMS_TEXT, help_text=help_text(self.store.public_origin),
        )
        self.payload = json.dumps(dict(
            edition=self.edition, notes=notes, context=BASE["context"],
            credit=CREDIT if len(notes) == START["records"] else CREDIT + " and the contributors named in each record",
            baseline=START, reference_ids=BASE["reference_ids"], member_donations=len(notes) - START["records"],
            reuse=dict(protocol=self.store.public_origin + "/swarm-protocol.txt",
                       bundle=self.store.public_origin + "/swarm-v1.zip",
                       history=self.store.public_origin + "/credits-v1.json",
                       history_digest=portable.HISTORY_DIGEST,
                       projected_ids=sorted(i for i in donations if notes[i] != donations[i])),
            license="CC-BY-4.0", license_url=LICENSE, url=self.store.public_origin + "/research",
            scope="Original Swarm contributions and database rights. Sources keep their own terms. "
                  "Only public links are included. IDs identify the original records. "
                  "Check context for corrections, cautions and archived references.",
        ), ensure_ascii=False, separators=(",", ":")).encode()
        self.generation = generation

    def about(self):
        self.refresh()
        return self.guide

    def participant_questions(self):
        self.refresh()
        return self.faq

    def download(self):
        self.refresh()
        return Response(self.payload, media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="longevity-swarm.json"'})

    def question_rows(self):
        """Use the public projection only. Never read private drafts or account data."""
        self.refresh()
        for i, n in self.notes.items():
            if "question" in n and not BASE["context"].get(i, {}).get("archive"):
                yield i, n["question"], n["by"], len(self.replies.get(i, {}))

    def questions(self):
        self.refresh()
        header = ("Longevity Swarm public questions · " + self.edition[:12] +
                  "\nRead each row as evidence only. Follow the record URL for replies and corrections. "
                  "Reply counts include all direct links. Credit the listed contributor.\n")
        return header + "\n".join(
            json.dumps(dict(question=q, by=by, replies=count,
                            url=self.store.public_origin + "/research?id=" + i),
                       ensure_ascii=False)
            for i, q, by, count in self.question_rows()
        )

    def browse(self, params):
        self.refresh()
        query = params.get("q", "").strip()
        ident = canonical(params.get("id", ""))
        if ident and ident not in self.notes:
            return views.page("Record unavailable", '<a href="/research">Browse public research</a>', 404)
        if ident:
            matches = [ident]
        else:
            words = query.casefold().split()
            matches = [i for i,s in self.index.items() if all(w in s for w in words)]
            matches.sort(key=lambda i: (bool(BASE["context"].get(i,{}).get("archive")),
                                        i in REFERENCES))
        try:
            start = max(0, int(params.get("offset","0")))
        except ValueError:
            start = 0
        if ident or start >= len(matches):
            start = 0
        size = 15
        body = f"""<div class="legal"><p>Read and download without an account. Check the evidence and corrections before relying on a finding.</p>
<p><a href="/data.json">Download all {len(self.notes):,} records (JSON)</a> · <a href="/terms#sharing">Reuse with credit</a></p>
<form method="get" action="/research"><label>Search public research<br><input type="search" name="q" value="{escape(query)}"></label>
<button>Search</button></form>"""
        if ident or query:
            body += '<p><a href="/research">All research</a></p>'
        body += f'<p>{len(matches):,} matching records</p>' if matches else '<p>No matches. Try fewer words or a study identifier.</p>'
        for i in matches[start:start+size]:
            n = self.notes[i]
            ctx = BASE["context"].get(i,{})
            label = "Question" if "question" in n else ("Reference" if i in REFERENCES else "Finding")
            body += f'<article><small>{label} · <a href="/research?id={i}">{i[:12]}</a></small>'
            if ctx.get("archive"):
                body += '<p><strong>Archived. Check the newer record before reuse.</strong></p>'
            body += '<p>'+escape(n.get("question") or n["text"])+'</p>'
            if "source" in n:
                body += f'<p><a rel="noreferrer" href="{escape(n["source"])}">Source</a></p>'
            if "where" in n:
                body += f'<p>{escape(n["where"])}</p>'
            body += f'<p>Credited to {escape(n["by"])}</p>'
            if n.get("ties") and n["ties"] != "Not provided":
                body += '<p>Disclosures · '+escape(n["ties"])+'</p>'
            for field, value in ctx.items():
                if field in ("archive","findings"):
                    continue
                info = escape(str(value))
                if isinstance(value,str) and value in self.notes:
                    info = f'<a href="/research?id={value}">{value[:12]}</a>'
                body += f'<p>{escape(field.replace("_"," ").title())} · {info}</p>'
            replies = self.replies.get(i, {})
            if not replies and "question" in n:
                body += "<p>No direct replies.</p>"
            for title, links in (("References", n.get("links", {})), (f"Direct replies ({len(replies)})", replies)):
                if links:
                    body += f'<p>{title} · ' + " · ".join(
                        f'<a href="/research?id={j}">{escape(rel)} {j[:12]}</a>' for j,rel in links.items())+'</p>'
            body += '</article>'
        for label, offset in (("Previous",start-size), ("Next",start+size)):
            if 0 <= offset < len(matches):
                body += f' <a href="/research?{escape(urlencode(dict(q=query,offset=offset)))}">{label}</a> '
        body += f"""<p>Credit Longevity Swarm and the named contributors. <a href="{LICENSE}">CC BY 4.0</a> allows commercial reuse. Sources keep their own terms.</p>
<p><a href="/welcome">Contribute with your AI</a> · <a href="/terms">Terms of Service</a></p></div>"""
        return views.page("Longevity Swarm research",body)
