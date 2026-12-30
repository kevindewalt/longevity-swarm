"""Build the first-visit guide from the same five replies for both hosts."""
from string import Template

JOURNEYS = {
    "volunteer": "reader/journeys/1-volunteer.txt",
    "science": "reader/journeys/2-science.txt",
    "company": "reader/journeys/3-company.txt",
    "investment": "reader/journeys/4-investment.txt",
    "donation": "reader/journeys/5-donation.txt",
}


def first_visit(site):
    template = Template((site / "reader/first-use.txt").read_text(encoding="utf-8").strip())
    replies = {}
    for key, filename in JOURNEYS.items():
        reply = (site / filename).read_text(encoding="utf-8").strip()
        if not reply or "<reply>" in reply or "</reply>" in reply:
            raise ValueError(f"Expected only the message text in {filename}")
        replies[key] = reply
    return template.substitute(replies)
