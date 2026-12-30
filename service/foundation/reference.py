"""Public documents shared by the anonymous guide and connected readers."""
from pathlib import Path

from foundation.portable import PROTOCOL


def document(name):
    return Path(__file__).with_name(name + ".txt").read_text(encoding="utf-8").strip()


TEXTS = {name: document(name) for name in ("constitution", "architecture", "instructions", "governance")}
# Quote the proposal in the combined guide so its five clauses cannot look
# like the five selectable journeys. Serve the original text on its own.
IN_GUIDE = dict(TEXTS, constitution="\n".join("> " + line if line else ">"
                                           for line in TEXTS["constitution"].splitlines()))
SECTIONS = (*TEXTS, "protocol", "principles")

# One public guide. Connected readers can fetch just the answer they need.
INVITATION = document("invitation_story")
EXPLAIN = document("why")
ROLES = ("volunteers", "researchers", "companies", "investors", "donors")
FAQ_GUIDES = ("faq", "faq vision", "faq full", *("faq " + role for role in ROLES))
INDEX = ("For a specific goal use read_swarm with guide='faq volunteers', 'faq researchers', "
         "'faq companies', 'faq investors' or 'faq donors'. For examples, rotation and the full "
         "reference use 'faq full'. If they want to join, resume setup in this chat. "
         "Use 'about' for help and 'terms' for exact terms.")
LOOKUP = ("For what the Swarm is, why join now or worries about AI slop use read_swarm guide='faq vision'. "
          "For system design and rules start with guide='faq'. Use the same guide for how it works. "
          "For formal text use guide='constitution', for LRI’s powers 'governance', for implementation "
          "'architecture', for AI behavior 'instructions' and for the exchange format 'protocol'. "
          "Use 'principles' only for the team's design checks. " + INDEX + " ")


def brief(guide, full):
    if guide == "faq vision":
        return INVITATION
    if guide == "faq":
        # Older clients know only this lookup. They also need the invitation.
        return "\n\n".join((INVITATION, EXPLAIN, INDEX))
    if guide == "faq full":
        return full
    if guide not in FAQ_GUIDES:
        raise ValueError(guide)
    role = guide.removeprefix("faq ")
    headings = [r.capitalize() for r in ROLES] + ["Questions across all five roles"]
    i = ROLES.index(role)
    start = full.index("\n" + headings[i] + "\n") + 1
    end = full.index("\n" + headings[i+1] + "\n", start)
    return full[start:end].strip()


def section(name, origin, operating_guide):
    if name == "principles":
        return document(name)
    if name == "protocol":
        return PROTOCOL.decode("utf-8")
    if name == "instructions":
        return TEXTS[name] + "\n\nFull connected operating guide\n\n" + operating_guide(origin)
    return TEXTS[name]
