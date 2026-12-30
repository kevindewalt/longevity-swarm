"""Deterministic public counts. No application sessions or member data."""

import json
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

from foundation.baseline import BASE, REFERENCES
from swarm.commons import key, require

CATALOG = json.loads(Path(__file__).with_name("citations.json").read_text())
require(
    key(CATALOG) == "2cdbca319ed51276f2cbe6fe569e800ffda89ddbc8a234351822933b128358eb",
    "Citation catalog changed",
)
INDEX = defaultdict(set)
for work, row in CATALOG.items():
    for pmid in row["pmid"]:
        INDEX["pmid:" + pmid].add(work)
    for field in ("pmcid", "doi"):
        if row[field]:
            INDEX[field + ":" + row[field].casefold()].add(work)

TOPICS = {
    "rapamycin": (),
    "cellular senescence": ("senescent cells", "senescent cell"),
    "calorie restriction": ("caloric restriction", "calorie restriction"),
    "DNA repair": (),
    "frailty": (),
    "mitochondria": ("mitochondrial",),
    "senolytics": ("senolytic",),
    "autophagy": (),
    "inflammation": ("inflammaging",),
    "biological age": ("epigenetic clock", "aging clock", "ageing clock"),
    "Alzheimer": (),
    "cancer": (),
    "stem cells": ("stem cell",),
    "telomeres": ("telomere",),
    "exercise": (),
    "metformin": (),
    "proteostasis": (),
    "epigenetics": ("epigenetic",),
    "sarcopenia": (),
    "NAD+": ("nicotinamide adenine dinucleotide",),
    "reprogramming": (),
    "cardiovascular": (),
    "immune aging": ("immunosenescence", "immune ageing"),
}
ARCHIVED = frozenset(i for i, v in BASE["context"].items() if v.get("archive"))


def kind(i, note):
    return (
        "references"
        if i in REFERENCES
        else "questions"
        if "question" in note
        else "research_notes"
    )


def pct(n, d):
    return round(n * 100 / d, 4) if d else None


def change(start, end):
    return {
        "opening": start,
        "closing": end,
        "net_change": end - start,
        "growth_pct": pct(end - start, start),
    }


def terms(label, literal=False):
    label = label.casefold().strip()
    if not literal:
        for topic, others in TOPICS.items():
            choices = list(dict.fromkeys([topic.casefold(), *others]))
            if label in choices:
                return choices
    return [label]


def matches(notes, patterns):
    return {
        i: n
        for i, n in notes.items()
        if i not in ARCHIVED
        and any(t in (n.get("question") or n["text"]).casefold() for t in patterns)
    }


def types(notes):
    counts = Counter(kind(i, n) for i, n in notes.items())
    return {k: counts[k] for k in ("references", "research_notes", "questions")}


@lru_cache(maxsize=16000)
def citation(url):
    p = urlsplit(url)
    domain = p.hostname or ""
    path = unquote(p.path).strip("/").casefold()
    ident = ""
    if domain == "pubmed.ncbi.nlm.nih.gov" and path.isdigit():
        ident = "pmid:" + path
    elif domain in ("doi.org", "dx.doi.org") and path.startswith("10."):
        ident = "doi:" + path
    elif domain in ("pmc.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov") and (
        m := re.search(r"articles/(pmc\d+)", path)
    ):
        ident = "pmcid:" + m[1]
    elif domain == "clinicaltrials.gov" and (m := re.search(r"\bnct\d{8}\b", path)):
        ident = "registry:" + m[0]
    choices = INDEX.get(ident, ())
    return (
        domain,
        ident,
        next(iter(choices)) if len(choices) == 1 else None,
        len(choices) > 1,
    )


def sources(notes):
    urls = {n["source"] for n in notes.values() if "source" in n}
    resolved = {url: citation(url) for url in urls}
    works = {w for _, _, w, _ in resolved.values() if w}
    articles = {w for w in works if "Journal Article" in CATALOG[w]["types"]}
    note_sources = [n["source"] for n in notes.values() if "source" in n]
    coverage = {
        n["source"]
        for i, n in notes.items()
        if i in REFERENCES and " · site coverage · " in n["where"]
    }
    journals = Counter(CATALOG[w]["journal"] for w in articles if CATALOG[w]["journal"])
    years = Counter(CATALOG[w]["year"] for w in articles if CATALOG[w]["year"])
    statuses = Counter(CATALOG[w]["status"] for w in works)
    normalized = {
        ident or url.split("#")[0] for url, (_, ident, _, _) in resolved.items()
    }
    classified = {
        u
        for u, (_, ident, w, _) in resolved.items()
        if w or u in coverage or ident.startswith("registry:")
    }
    result = {
        "records_with_source": len(note_sources),
        "distinct_raw_urls": len(urls),
        "distinct_reference_urls": len(
            {n["source"] for i, n in notes.items() if i in REFERENCES}
        ),
        "distinct_normalized_urls": len(normalized),
        "distinct_domains": len({v[0] for v in resolved.values()}),
        "source_occurrences": len(note_sources),
        "repeated_url_occurrences": len(note_sources) - len(urls),
        "catalog_match_pct": pct(
            sum(bool(w) for _, _, w, _ in resolved.values()), len(urls)
        ),
        "identified_works": len(works),
        "identified_journal_articles": len(articles),
        "article_definition": "Distinct catalog works explicitly typed Journal Article. Partial count. One study may have several articles.",
        "reviews": sum(
            any("review" in t.casefold() for t in CATALOG[w]["types"]) for w in works
        ),
        "preprints": sum(
            any(t.casefold() == "preprint" for t in CATALOG[w]["types"]) for w in works
        ),
        "trial_registrations": sum(i.startswith("registry:") for i in normalized),
        "site_coverage_urls": len(coverage),
        "distinct_journals": len(journals),
        "article_years": dict(sorted(years.items())),
        "top_journals": sorted(journals.items(), key=lambda pair: (-pair[1], pair[0]))[
            :10
        ],
        "matched_catalog_urls": sum(bool(w) for _, _, w, _ in resolved.values()),
        "unmatched_catalog_urls": sum(not w for _, _, w, _ in resolved.values()),
        "unclassified_urls": len(urls - classified),
        "classified_url_pct": pct(len(classified), len(urls)),
        "ambiguous_matches": sum(a for _, _, _, a in resolved.values()),
        "catalog_status": dict(statuses),
        "catalog_date": "2026-12-25",
        "journal_articles_without_year": len(articles) - sum(years.values()),
        "works_with_multiple_urls": sum(
            n > 1 for n in Counter(w for _, _, w, _ in resolved.values() if w).values()
        ),
        "untyped_catalog_works": sum(not any(CATALOG[w]["types"]) for w in works),
        "other_identified_publication_types": dict(
            Counter(
                t
                for w in works
                for t in CATALOG[w]["types"]
                if t and t != "Journal Article" and "Research Support" not in t
            )
        ),
        "classification": "One work can have several types. Unmatched URLs include site coverage. Only the catalog subset has verified publication metadata.",
        "status_note": "Catalog flags are a dated screen. Check the original source for current notices.",
        "identified_dois": sum(bool(CATALOG[w]["doi"]) for w in works),
        "identified_pmids": sum(len(CATALOG[w]["pmid"]) for w in works),
        "identified_pmcids": sum(bool(CATALOG[w]["pmcid"]) for w in works),
    }
    return result


def graph(notes):
    tags = {i: kind(i, n) for i, n in notes.items()}
    edges = [(i, j, k) for i, n in notes.items() for j, k in n.get("links", {}).items()]
    require(all(j in tags for _, j, _ in edges), "Dangling public relationship")
    pairs = Counter(tags[i] + "_to_" + tags[j] for i, j, _ in edges)
    verbs = Counter(k for _, _, k in edges)
    source = {i for i, _, _ in edges}
    target = {j for _, j, _ in edges}
    q = {i for i, t in tags.items() if t == "questions"}
    answers = Counter(
        j
        for i, j, _ in edges
        if j in q and tags[i] == "research_notes" and "source" in notes[i]
    )
    return {
        "links_total": len(edges),
        "by_endpoint": dict(pairs),
        "uses": verbs["uses"],
        "challenges": verbs["challenges"],
        "corrects": verbs["corrects"],
        "reference_to_reference": pairs["references_to_references"],
        "links_touching_archive": sum(
            i in ARCHIVED or j in ARCHIVED for i, j, _ in edges
        ),
        "with_incoming_links": len(target),
        "with_outgoing_links": len(source),
        "linked_records": len(source | target),
        "isolated_records": len(notes) - len(source | target),
        "questions_with_any_reply": len(target & q),
        "questions_with_sourced_reply": len(answers),
        "questions_without_sourced_reply": len(q) - len(answers),
        "questions_with_multiple_sourced_replies": sum(v > 1 for v in answers.values()),
        "questions_challenged": len(
            {j for _, j, k in edges if k == "challenges" and j in q}
        ),
        "questions_corrected": len(
            {j for _, j, k in edges if k == "corrects" and j in q}
        ),
    }


def topic_summary(notes, patterns):
    found = matches(notes, patterns)
    q = {i for i, n in found.items() if "question" in n}
    replies = {
        j
        for i, n in notes.items()
        if i not in ARCHIVED and i not in REFERENCES and "source" in n
        for j in n.get("links", {})
        if j in q
    }
    links = Counter(k for n in found.values() for k in n.get("links", {}).values())
    works = {citation(n["source"])[2] for n in found.values() if "source" in n}
    return dict(
        terms=patterns,
        records=len(found),
        **types(found),
        share_pct=pct(len(found), len(notes.keys() - ARCHIVED)),
        public_donations=len(found.keys() - BASE["notes"].keys()),
        identified_journal_articles=sum(
            "Journal Article" in CATALOG[w]["types"] for w in works if w
        ),
        questions_with_sourced_reply=len(replies),
        questions_without_sourced_reply=len(q - replies),
        outgoing_links=dict(links),
        examples=list(reversed(found))[:3],
    )


def summarize(notes):
    counts = types(notes)
    extra = notes.keys() - BASE["notes"].keys()
    donated_questions = sum("question" in notes[i] for i in extra)
    archived = len(notes.keys() & ARCHIVED)
    context = {i: v for i, v in BASE["context"].items() if i in notes}
    related = graph(notes)
    literature = sources(notes)
    current = dict(
        records_total=len(notes),
        records_current=len(notes) - archived,
        records_archived=archived,
        references_current=len((notes.keys() & REFERENCES) - ARCHIVED),
        **counts,
        foundational_records=len(BASE["notes"]),
        project_imports_since_start=0,
        distinct_identified_works=literature["identified_works"],
        uses=related["uses"],
        challenges=related["challenges"],
        corrects=related["corrects"],
        public_donations=len(extra),
        donated_questions=donated_questions,
        donated_findings=len(extra) - donated_questions,
        links_total=related["links_total"],
        reference_to_reference=related["reference_to_reference"],
        questions_with_sourced_reply=related["questions_with_sourced_reply"],
        distinct_source_urls=literature["distinct_raw_urls"],
        identified_journal_articles=literature["identified_journal_articles"],
    )
    require(
        sum(counts.values()) == len(notes) and BASE["notes"].keys() <= notes.keys(),
        "Incomplete public record",
    )
    return {
        "current": current,
        "public_edition": key([notes, context]),
        "links": related,
        "sources": literature,
        "context": {
            "records": len(context),
            "flags": dict(
                Counter(k for v in context.values() for k, a in v.items() if a)
            ),
        },
        "topics": {label: topic_summary(notes, terms(label)) for label in TOPICS},
    }
