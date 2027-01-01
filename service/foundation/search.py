"""Authenticated, append-only note search. Posting keys never contain plain words."""
import hmac
import re
import unicodedata

from swarm.commons import key, require
from foundation import baseline

SIZE = 16
REFERENCE = "Swarm library · reference"
VERSION = "postings-v4"

# Expand only at lookup. Existing and future notes keep their literal postings.
# Deliberately exclude abbreviations (CR), broader diets and implied outcomes.
_FORMS = (
    ("aging", "ageing"), ("calorie", "calories", "caloric"),
    ("mouse", "mice"), ("monkey", "monkeys"), ("rat", "rats"),
    ("tumor", "tumour"), ("tumors", "tumours"), ("fiber", "fibre"),
    ("fibrosis", "fibrotic"), ("signaling", "signalling"),
    ("randomized", "randomised"), ("analyzed", "analysed"),
    ("telomere", "telomeres"), ("mitochondria", "mitochondrial"),
)
FORMS = {w: group for group in _FORMS for w in group}


def variants(query):
    """Quoted input preserves literal AND search. Never expand IDs or names by prefix."""
    query = query.strip()
    if query.startswith('"') and query.endswith('"'):
        return {}
    return {w: list(FORMS[w]) for w in words(query) if w in FORMS}


def words(s):
    s = unicodedata.normalize("NFKD", s.casefold()).replace("degrey", "de grey")
    return re.findall(r"[^\W_]+", "".join(c for c in s if not unicodedata.combining(c)))


def tag(db, token):
    return hmac.digest(db.store.index_key, token.encode(), "sha256")[:16]


def reference(note):
    return note.get("by") == REFERENCE or (
        note.get("by") == baseline.CREDIT and key(note) in baseline.REFERENCES)


def tokens(note):
    yield "library" if reference(note) else "discussion"
    if "question" in note:
        yield "questions"
    if "by" in note:
        yield "author:" + note["by"]
    for parent, relation in note.get("links", {}).items():
        yield "parent:" + parent
        if relation in ("challenges", "corrects"):
            yield "objection:" + parent
    for term in set(words(" ".join(v for v in note.values() if isinstance(v, str)))):
        yield "word:" + term


def postings(db, seq, note):
    return [(tag(db, t), seq) for t in tokens(note)]


def add(db, seq, note):
    rows = postings(db, seq, note)
    if db.store.local:
        db.conn.executemany("INSERT INTO swarm_terms VALUES(?,?)", rows)
    else:
        with db.conn.cursor() as cur:
            cur.executemany("INSERT INTO swarm_terms VALUES(%s,%s)", rows)


def bulk_index(db, entries):
    if db.store.local:
        db.conn.executemany("INSERT INTO swarm_terms VALUES(?,?)", entries)
    else:
        with db.conn.cursor().copy("COPY swarm_terms (term,seq) FROM STDIN") as stream:
            for row in entries:
                stream.write_row(row)


def install(db):
    db.run("CREATE INDEX IF NOT EXISTS swarm_kseq ON private_beta(kind,seq)")
    db.run("CREATE INDEX IF NOT EXISTS swarm_expires ON private_beta(until_at) WHERE until_at IS NOT NULL")
    db.run("CREATE TABLE IF NOT EXISTS swarm_terms(term BYTEA NOT NULL, seq BIGINT NOT NULL, PRIMARY KEY(term,seq))")
    if db.get("meta", "index") != VERSION:
        rebuild(db)


def index_context(db, ident, info):
    """Index only a host's own signed import decisions, never a reader's verdict."""
    row = db.run("SELECT seq FROM private_beta WHERE kind='note' AND id=?", (ident,)).fetchone()
    require(row, "Missing catalog record")
    for flag in ("archive", "findings"):
        if info.get(flag):
            db.run("INSERT INTO swarm_terms VALUES(?,?)", (tag(db, flag), row[0]))

    if info.get("findings"):
        # Match a paper title even when the summary uses simpler words. Only
        # inherit the title of a direct reference with the same source URL.
        n = db.get("note", ident)
        terms = set(words(" ".join(v for v in n.values() if isinstance(v, str))))
        for parent, relation in n.get("links", {}).items():
            if relation == "uses":
                ref = db.get("note", parent)
                if reference(ref) and ref.get("source") == n.get("source"):
                    terms.update(words(ref["text"]))
        bulk_index(db, ((tag(db, "summary:" + term), row[0]) for term in terms))


def apply_context(db, changes):
    db.put("meta", "curated", True)
    for ident, info in changes.items():
        require(not db.get("context", ident), "Context already recorded")
        require(not (info.get("archive") and info.get("findings")), "Conflicting view")
        for ref in ("use", "version", "notice", "disclosure"):
            if info.get(ref):
                require(db.get("note", info[ref]), "Missing related entry")
        db.put("context", ident, info)
        index_context(db, ident, info)


def reading_context(db, notes):
    if not notes:
        return {}
    slots = ",".join("?" for _ in notes)
    rows = db.run("SELECT id,data FROM private_beta WHERE kind='context' AND id IN ("+slots+")", tuple(notes))
    return {i: db.decode("context", i, blob) for i, blob in rows}


def rebuild(db):
    # Only the derived index. PostgreSQL row-by-row deletion of millions of
    # postings can exceed the normal statement deadline. Both paths roll back
    # with the rebuild transaction if any original note fails validation.
    db.run("DELETE FROM swarm_terms" if db.store.local else "TRUNCATE TABLE swarm_terms")
    total, after = 0, 0
    while True:
        batch = db.run("SELECT seq,id,data FROM private_beta WHERE kind='note' AND seq>? ORDER BY seq LIMIT 500", (after,)).fetchall()
        if not batch:
            break
        def entries():
            for seq, ident, blob in batch:
                n = db.decode("note", ident, blob)
                require(key(n) == ident, "Bad note")
                yield from postings(db, seq, n)
        bulk_index(db, entries())
        after = batch[-1][0]
        total += len(batch)
    for seq, ident, blob in db.run("SELECT seq,id,data FROM private_beta WHERE kind='receipt'"):
        db.index_receipt(seq, db.decode("receipt", ident, blob))
    for ident, info in db.all("context").items():
        index_context(db, ident, info)
    db.put("meta", "index", VERSION)
    db.changed = True
    return total


def head(db):
    if db.changed:
        # Preserve the protocol's exact canonical edition. Only writes pay this cost.
        ids = [x[0] for x in db.run("SELECT id FROM private_beta WHERE kind='note' ORDER BY id")]
        result = {"edition": key(ids), "count": len(ids)}
        db.put("meta", "head", result)
        db.changed = False
        return result
    return db.get("meta", "head")


def resolve(db, prefix):
    require(re.fullmatch("[0-9a-f]{12,64}", prefix), "Use a unique note ID.")
    if prefix[:12] in baseline.PREFIX and db.get("foundation", "day-zero"):
        prefix = baseline.canonical(prefix)
    rows = db.run("SELECT id,data FROM private_beta WHERE kind='note' AND id>=? AND id<=? LIMIT 2",
                  (prefix, prefix.ljust(64, 'f'))).fetchall()
    require(len(rows) == 1, "Use a unique note ID.")
    i, data = rows[0]
    return i, db.decode("note", i, data)


def _matches(db, groups, since, before, hide_archive, *, donated=False, oldest=False):
    """Scan each spelling of the rarest term independently in index order.

    An unbounded IN + sort on the leading term can read every hit for a common
    word. Each leading spelling supplies at most one page plus a lookahead.
    """
    if len(groups) > 1:
        def frequency(group):
            return sum(len(db.run(
                "SELECT seq FROM swarm_terms WHERE term=? LIMIT 512", (token,)
            ).fetchall()) for token in group)
        groups.sort(key=frequency)
    sql = "SELECT a.seq FROM swarm_terms a WHERE a.seq>? AND a.seq<? AND a.term=?"
    args = []
    for group in groups[1:]:
        binds = ",".join("?" for _ in group)
        sql += f" AND EXISTS(SELECT 1 FROM swarm_terms b WHERE b.term IN ({binds}) AND b.seq=a.seq)"
        args.extend(group)
    if donated:
        # Membership of the public projection is authoritative. Query the existing
        # postings to cover both old and new donations without a reindex or relabel.
        sql += (" AND EXISTS(SELECT 1 FROM private_beta n JOIN private_beta p "
                "ON p.kind='public' AND p.id=n.id WHERE n.kind='note' AND n.seq=a.seq)"
                " AND NOT EXISTS(SELECT 1 FROM swarm_terms q WHERE q.term=? AND q.seq=a.seq)")
        args.append(tag(db, "questions"))
    if hide_archive:
        sql += " AND NOT EXISTS(SELECT 1 FROM swarm_terms c WHERE c.term=? AND c.seq=a.seq)"
        args.append(tag(db, "archive"))
    sql += " ORDER BY a.seq ASC LIMIT ?" if oldest else " ORDER BY a.seq DESC LIMIT ?"
    found = {seq for token in groups[0]
             for seq, in db.run(sql, (since, before, token, *args, SIZE+1))}
    return sorted(found, reverse=not oldest)[:SIZE+1]


def review_chain(matches, fetch):
    """Follow corrections and challenges to each other, once per note."""
    pending = list(matches)
    visited = set(matches)
    result = {}
    while pending:
        batch = pending[-200:]  # bound SQL parameters, not the number of replies
        del pending[-len(batch):]
        for ident, note in fetch(batch):
            result[ident] = note
            if ident not in visited:
                visited.add(ident)
                pending.append(ident)
    return result


def reviews(db, matches):
    def fetch(batch):
        terms = [tag(db, "objection:" + i) for i in batch]
        slots = ",".join("?" for _ in terms)
        rows = db.run(
            "SELECT id,data FROM private_beta WHERE kind='note' AND seq IN "
            f"(SELECT seq FROM swarm_terms WHERE term IN ({slots})) "
            "AND NOT EXISTS (SELECT 1 FROM swarm_terms a WHERE a.seq=private_beta.seq AND a.term=?) "
            "ORDER BY seq", (*terms, tag(db, "archive")))
        for i, blob in rows:
            yield i, db.decode("note", i, blob)

    return review_chain(matches, fetch)


def recent_challenges(db, matches, context):
    """One preview per target before a second. Preserve all replies by ID."""
    if not matches:
        return {}, []
    targets = dict.fromkeys(matches)
    # Follow a curated interpretation down one hop. Arbitrary member links
    # cannot enlarge the query. Preview the first two sources per summary.
    for ident, note in matches.items():
        if context.get(ident, {}).get("findings"):
            parents = [p for p, rel in note.get("links", {}).items() if rel == "uses"]
            targets.update(dict.fromkeys(parents[:2]))
    # Exclude already visible and retired records before limiting. One extra
    # per target is sufficient to tell the reader which threads have more.
    slots = ",".join("?" for _ in matches)
    shown = f"SELECT seq FROM private_beta WHERE kind='note' AND id IN ({slots})"
    part = ("SELECT seq, ? AS target FROM (SELECT t.seq FROM swarm_terms t WHERE t.term=? "
            "AND t.seq NOT IN (SELECT seq FROM shown) "
            "AND NOT EXISTS(SELECT 1 FROM swarm_terms a WHERE a.term=? AND a.seq=t.seq) "
            "ORDER BY t.seq DESC LIMIT 5) recent")
    sql = f"WITH shown AS ({shown}) " + " UNION ALL ".join(part for _ in targets)
    args = list(matches)
    archive = tag(db, "archive")
    for parent in targets:
        args.extend((parent, tag(db, "objection:" + parent), archive))
    # Multiple targets can share a single challenge. Count it once.
    links = {}
    for seq, parent in db.run(sql, args):
        links.setdefault(parent, []).append(seq)
    if not links:
        return {}, []
    rounds = [(rank, -seq) for seqs in links.values()
              for rank, seq in enumerate(sorted(seqs, reverse=True))]
    chosen = list(dict.fromkeys(-s for _, s in sorted(rounds)))[:4]
    more = [p for p, seqs in links.items() if any(seq not in chosen for seq in seqs)]
    placeholders = ",".join("?" for _ in chosen)
    found = db.run("SELECT seq,id,data FROM private_beta WHERE kind='note' AND seq IN ("
                   + placeholders + ")", chosen)
    entries = {seq: (i, db.decode("note", i, blob)) for seq, i, blob in found}
    require(len(entries) == len(chosen), "Index out of date")
    return dict(entries[s] for s in chosen), more


def page(db, command, member, since=0, *, oldest_sample=False):
    """Descending sequence with an exclusive cursor. New appends never shift later pages."""
    before = 2**63 - 1
    match = re.fullmatch(r"more ([0-9]{1,19}) (.+)", command)
    if match:
        before, command = int(match[1]), match[2]
        require(0 < before < 2**63, "Invalid cursor")
    require(len(command) <= 240, "Search too long")
    if command.startswith("id "):
        ident, note = resolve(db, command[3:])
        return {ident: note}, None
    mode, _, query = command.partition(" ")
    if mode in ("findings", "summaries", "donations") and not query:
        groups = [("findings",)]
    elif mode == "within":
        prefix, _, query = query.partition(" ")
        ident, _ = resolve(db, prefix)
        groups = [("parent:" + ident,)]
        if query:
            terms = list(dict.fromkeys(words(query)))
            require(0 < len(terms) <= 12, "Use 1 to 12 search words")
            groups.extend(("word:" + w,) for w in terms)
    elif command.startswith(("find ", "findings ", "summaries ", "donations ")):
        focused = mode in ("findings", "summaries")
        namespace = "summary:" if focused else "word:"
        query = command.split(" ", 1)[1]
        terms = list(dict.fromkeys(words(query)))
        require(0 < len(terms) <= 12, "Use 1 to 12 search words")
        forms = variants(query)
        groups = list(dict.fromkeys(tuple(namespace + form for form in forms.get(w, [w]))
                                    for w in terms))
    elif command.startswith("disputes "):
        groups = [("objection:" + resolve(db, command[9:])[0],)]
    elif command.startswith("replies "):
        groups = [("parent:" + resolve(db, command[8:])[0],)]
    else:
        require(command in ("all", "library", "discussion", "mine", "changes", "questions", "archive", "findings"), "Unknown view")
        groups = [] if command in ("all", "changes") else [
            ("author:" + member if command == "mine" else command,)
        ]
    if groups:
        hide = command in ("discussion", "library", "questions") or command.startswith("find ")
        seq = [] if mode == "donations" else _matches(
            db, [tuple(tag(db, t) for t in g) for g in groups], 0, before, hide, oldest=oldest_sample)
        if mode in ("findings", "donations"):
            general = [[tag(db, "word:" + form) for form in forms.get(w, [w])]
                       for w in terms] if query else [[tag(db, "discussion")]]
            donated = _matches(db, general, 0, before, True, donated=True)
            seq = sorted(set(seq).union(donated), reverse=True)[:SIZE+1]
    else:
        query = "SELECT a.seq FROM private_beta a WHERE a.seq>? AND a.seq<? AND a.kind='note'"
        args = (since if command == "changes" else 0, before, SIZE+1)
        seq = [r[0] for r in db.run(query+" ORDER BY a.seq DESC LIMIT ?", args)]
    if not seq:
        return {}, None
    binds = ",".join("?" for _ in seq[:SIZE])
    found = db.run("SELECT id,data FROM private_beta WHERE kind='note' AND seq IN ("+binds+") ORDER BY seq DESC", seq[:SIZE])
    rows = {i: db.decode("note", i, blob) for i, blob in found}
    require(len(rows) == min(SIZE, len(seq)), "Index out of date")
    if oldest_sample:
        return rows, None
    return rows, f"more {seq[SIZE-1]} {command}" if len(seq) > SIZE else None
