"""Local experiment. Combine chosen copies and share one approved note. No network."""
import argparse
from datetime import date
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from hashlib import sha256


def key(value):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(text.encode("utf-8")).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def links(note):
    return note.get("links", {})


def validate(note):
    require(type(note) is dict and note.keys() <= {
        "question", "text", "by", "ties", "source", "where", "links",
        "check", "scope", "limit", "as_of"
    }, "Unexpected field. Keep workspaces and private goals separate.")
    require(("question" in note) != ("text" in note), "Give one question or statement")
    refs = links(note)
    require(type(refs) is dict and all(r in ("uses", "challenges", "corrects")
                                      for r in refs.values()), "Invalid link")
    for k, v in note.items():
        if k != "links":
            require(type(v) is str and v.strip(), "Empty field")
            check = v
            if k in ("text", "question", "ties", "where"):
                check = v.translate({10: None, 13: None, 9: None})
            require(check.isprintable(), "Unexpected control character")

    if "source" in note:
        url = urlsplit(note["source"])
        require(url.scheme == "https" and url.hostname and not url.username and not url.password,
                "Use a public HTTPS source")
    if note.keys() & {"check", "scope", "limit", "as_of"}:
        require({"text","source","where","scope","limit","as_of","check"} <= note.keys()
                and refs and note["check"] in ("supports","contradicts","not_found","incomplete"),
                "A check needs a target, scope, limit, dated citation and outcome")
        require(date.fromisoformat(note["as_of"]).isoformat() == note["as_of"], "Expected YYYY-MM-DD")


def bundle(items):
    """A set, independent of file order. The ID covers wording, links and credit."""
    rows = {}
    for note in items:
        validate(note)
        rows[key(note)] = note
    for note in rows.values():
        require(links(note).keys() <= rows.keys(), "Missing referenced note")
    return {"edition": key(sorted(rows)), "notes": rows}


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Duplicate JSON field")
    return data


def parse(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)


def load(path):
    data = parse(path)
    require(type(data) is dict and type(data.get("notes")) is dict, "Expected a notes file")
    require(bundle(data["notes"].values()) == data, "Changed ID, edition or extra field")
    return data["notes"]


def read(copies, folders):
    """Union by content ID. Reject incomplete or changed inputs instead of inferring deletion."""
    rows = {}
    for path in copies:
        rows.update(load(path))
    for folder in folders:
        require(folder.is_dir(), "A selected folder is unavailable")
        for path in folder.glob("*.json"):
            require(not path.is_symlink(), "Unexpected linked file")
            note = parse(path)
            validate(note)
            require(key(note) == path.stem, "Changed contribution")
            rows[path.stem] = note
    return bundle(rows.values())


def preview(base, note, folder):
    """A proposal binds the actual audience directory, exact text, credit and base."""
    validate(note)
    require(folder.is_dir(), "Choose an existing exchange directory")
    require(links(note).keys() <= base["notes"].keys(), "Unknown parent. Keep this note private.")
    require(key(note) not in base["notes"], "Already in the selected copies. Verify the exact destination before retrying.")
    destination = folder.resolve()
    identity = destination.stat()
    proposal = dict(destination=str(destination), directory=[identity.st_dev, identity.st_ino],
                    edition=base["edition"], id=key(note), note=note)
    return dict(proposal, confirm=key(proposal))


def share(base, note, folder, approved):
    """Simulate consent locally. A confirmation digest is not authentication."""
    # If a read already includes our write after a lost response, report it without writing.
    ident = key(note)
    if ident in base["notes"]:
        existing = folder.resolve() / (ident + ".json")
        require(existing.is_file() and not existing.is_symlink() and parse(existing) == note,
                "Already seen elsewhere. No new copy was written.")
        return existing
    plan = preview(base, note, folder)
    require(approved == plan["confirm"], "Review the exact note, base and destination again")
    # Never serialize the base, a private workspace, or the approval into a contribution.
    dest = Path(plan["destination"]) / (plan["id"] + ".json")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=dest.parent) as buf:
        json.dump(note, buf, ensure_ascii=False, sort_keys=True, indent=2)
        buf.flush()
        try:
            os.link(buf.name, dest)
        except FileExistsError:
            require(not dest.is_symlink() and parse(dest) == note, "Conflicting copy")
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="Known notes.json")
    parser.add_argument("--also", action="append", type=Path, default=[], help="Additional notes file")
    parser.add_argument("--read", action="append", type=Path, default=[], help="Chosen exchange folder")
    parser.add_argument("--note", type=Path, help="One proposed note")
    parser.add_argument("--to", type=Path, help="Existing local exchange folder")
    parser.add_argument("--approve", help="Exact preview confirmation after review")
    args = parser.parse_args()
    try:
        base = read([args.base, *args.also], args.read)
        if args.note is None and args.to is None and args.approve is None:
            result = base
        else:
            require(args.note and args.to, "Supply one note and its destination")
            note = parse(args.note)
            if args.approve is None:
                result = preview(base, note, args.to)
            else:
                result = {"saved": str(share(base, note, args.to, args.approve))}
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    except (OSError, ValueError, TypeError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
