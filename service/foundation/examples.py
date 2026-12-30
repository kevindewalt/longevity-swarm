"""Short examples for readers who can fetch only the guide.

Each summary is tied to exact public records. Only reviewed wording enters
instructions. The public projection supplies credit and current reply counts.
"""

MICE = "acf7ee66ff7e46d8cf4612a54baa7725e919b43ee270cf9b748384b80e7f70b3"
VOICE = "b088a0ce33cf51c631912bd22a9063b10ff378a14945430676b99ed8bc21cefd"
CAMPAIGNS = "a78b6257e5a0520ab1d11178d7e048427de73f4798cdd45db91c2070eaded426"

EXAMPLES = (
    ("Volunteer", MICE, None,
     "Did treated mice live longer because the treatment worked, or did the other mice die unusually early? "
     "A volunteer could compare the untreated group with similar mice in other studies."),
    ("Researcher", "7d9232633bec405b27a019e525ca8075d7b566f336b31513d491f258f464f063", VOICE,
     "Could a change in someone’s voice come from a new phone? A reply points to device information in "
     "Bridge2AI-Voice. Check how many people have repeat recordings before planning a comparison over time."),
    ("Across fields", "841f9c397f4ecaa7bb11184316b6e9b980b597e946a20a8c3a379328f1b2bdc2", None,
     "Plant ecologists ask whether a meadow is taller because different species grow there or because "
     "the same species grew taller. A contributor applied that distinction to trial recruitment. "
     "Two biological age measures each selected 219 people in a hypothetical comparison. The groups "
     "matched on age band, sex and smoking status, yet only 79 people appeared on both lists. "
     "Would the two measures identify different risks in another population?"),
    ("Company", "02bbdfd53888985dbfbbc465b80ffc9deb13872d7fd3311569bf299b89535c8e", VOICE,
     "Someone looking into voice changes can discover Cephalgo through a reply about its conference poster. "
     "The company simulated a software update. A useful next check would compare the same recordings "
     "before and after a real update."),
    ("Investor", "21184fbbd4bbc7628cdbefa4b84811496a35ab6ab6ff61bf3f37b14c2b623dcd", None,
     "One reference describes BioAge Labs’ 2023 plans for a BGE-105 trial."),
    ("Investor", "13e9cf8b330b9ebcd6ce1369778cec8b864e399c3038837b8663861b43b68344", None,
     "A 2024 reference reports that BioAge Labs ended the STRIDES trial. Check the trial registry "
     "and current program status before drawing conclusions. Neither a trial plan nor a trial ending "
     "establishes whether a company is raising money today."),
    ("Donor", "46378457020921e760847a93654f8c1b9471587267b7a8986af94ef2b49d8811", CAMPAIGNS,
     "What came of the MitoSENS campaign? A reply traces it to a 2016 paper that acknowledges "
     "Lifespan.io funding. Compare the experiment reported in the paper with the campaign’s promise. "
     "That trail alone cannot tell you what one donor paid for."),
)


def render(notes, replies, context):
    def available(ident):
        return (ident in notes and not context.get(ident, {}).get("archive")
                and not any(r in ("corrects", "challenges") for r in replies.get(ident, {}).values()))

    questions = [i for i, n in notes.items() if "question" in n and not context.get(i, {}).get("archive")]
    empty = sum(not replies.get(i) for i in questions)
    rows = [f"In this edition, {empty:,} of {len(questions):,} current questions have no direct replies. "
            "Related work may still exist. These examples describe records in the Swarm. "
            "The credits belong to the records, not necessarily to the reader or the study authors."]
    for audience, ident, parent, summary in EXAMPLES:
        if not available(ident):
            continue
        credit = f"{notes[ident]['by']} · {ident[:12]}"
        if parent:
            related = replies.get(parent, {})
            if not available(parent) or related.get(ident) != "uses":
                continue
            credit += f" · question {parent[:12]} has {len(related)} direct " + ("reply" if len(related) == 1 else "replies")
        rows.append(f"{audience} · {credit}\n{summary}")
    return "\n\n".join(rows)
