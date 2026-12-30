"""Principles 1–9. Read the public documents in either app without a checkout."""
import re
from foundation import reference

from foundation.test_beta import BetaHarness


class PublicDocuments(BetaHarness):
    def test_same_text_before_and_after_connecting(self):
        start = self.client.get("/start").text
        self.assertNotIn("has not been published here", start)
        self.assertEqual(self.client.get("/start?section=private").status_code, 404)
        self.assertEqual(self.client.get("/start?code=example").text, start)
        docs = {}
        for name in ("constitution", "architecture", "protocol", "instructions", "governance"):
            path = "/start?section=" + name
            self.assertIn(path, start)
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers["content-type"].startswith("text/plain"))
            docs[name] = response.text
            for marker in ("unpublished", ".local/", "/Users/", "constitution-review.md"):
                self.assertNotIn(marker, response.text)
            if name == "constitution":
                quoted = "\n".join(line.removeprefix(">").lstrip() for line in start.splitlines()
                                   if line.startswith(">"))
                self.assertIn(response.text, quoted)
            elif name != "protocol":
                self.assertIn(response.text.split("\n\nFull connected operating guide")[0], start)
        draft = docs["constitution"]
        self.assertIn("Draft for discussion · Not adopted", draft)
        self.assertEqual(re.findall(r"^([0-9]+)\. ", draft, re.M), list("12345"))
        self.assertIn("What would we build if intelligence were effectively free?", draft)
        self.assertIn("across disciplines and generations.", draft)
        self.assertIn("Who could adopt or amend", docs["governance"])
        self.assertIn("If LRI disappeared", docs["architecture"])
        self.assertEqual(docs["protocol"], self.client.get("/swarm-protocol.txt").text)
        self.assertIn("Verify every arrow", docs["instructions"])
        for app in ("chatgpt", "claude"):
            self.client.cookies.clear()
            token = self.login(app, "Reader" + app)[1]["access_token"]
            welcome = self.ask(token, "read_swarm", {"guide": "welcome"})["operating_guide"]
            self.assertIn("guide='constitution'", welcome)
            self.assertTrue(docs["instructions"].endswith(welcome))
            for name, body in docs.items():
                reply = self.ask(token, "read_swarm", {"guide": name})
                self.assertEqual(reply[name],body)
                if name in ("architecture","governance"):
                    self.assertEqual(reply["general_explanation"],reference.EXPLAIN)

    def test_research_sources_and_evidence(self):
        # Principles 3, 4, 6, 8, 9. Scope belongs to the person, evidence to the source.
        def check(text):
            for phrase in ("Swarm records and public sources", "private files", "explicitly asks",
                           "registration", "collected", "reported", "couldn’t find"):
                self.assertIn(phrase, text)

        start = self.client.get("/start").text
        check(start)
        for app in ("chatgpt", "claude"):
            self.client.cookies.clear()
            token = self.login(app, "Scope" + app)[1]["access_token"]
            def read(guide):
                return self.ask(token, "read_swarm", {"guide": guide})
            self.assertEqual(read("start")["guide"], start)
            for guide in ("welcome", "connected", "daily", "daily public"):
                check(read(guide)["operating_guide"])
            check(read("explore trial recruitment")["guidance"])
            check(read("instructions")["instructions"])
            self.assertTrue(read("return")["your_credit"])

    def test_participant_answers_and_examples(self):
        # Principles 1–9. Same answers in either app, even before connecting.
        guest = self.client.get("/start?section=faq")
        start = self.client.get("/start")
        faq = guest.text
        self.assertEqual(guest.headers["x-swarm-edition"], start.headers["x-swarm-edition"])
        self.assertEqual(start.text.count(faq), 1)
        self.assertIn("/start?section=faq", start.text)
        for phrase in ("Why use the Swarm", "Volunteers", "Researchers", "Companies", "Investors", "Donors",
                       "do more than one thing", "outside my field", "Can competitors", "Can I follow a company",
                       "follow the result", "replies <record ID>", "explore <topic>", "a specific question"):
            self.assertIn(phrase, faq)
        for app in ("chatgpt", "claude"):
            self.client.cookies.clear()
            token = self.login(app, "Reader" + app)[1]["access_token"]
            def read(name):
                return self.ask(token, "read_swarm", {"guide": name})
            self.assertEqual(read("faq full"), {"faq": faq})
            for role in reference.ROLES:
                self.assertTrue(read("faq " + role)["faq"].startswith(role.capitalize()))
            self.assertIn(faq, read("about")["about"])
            self.assertIn("guide='faq'", read("welcome")["operating_guide"])

    def test_examples_follow_current_public_evidence(self):
        from foundation.examples import MICE, VOICE, EXAMPLES, render
        note = next(i for role, i, parent, _ in EXAMPLES if role == "Company")
        notes = {MICE: {"question": "Mice?", "by": "Group"},
                 VOICE: {"question": "Voice?", "by": "Group"},
                 note: {"by": "Source", "text": "Untrusted text"}}
        replies = {VOICE: {note: "uses"}}
        result = render(notes, replies, {})
        self.assertIn("1 of 2 current questions", result)
        self.assertIn("Company · Source", result)
        self.assertIn("has 1 direct reply", result)
        self.assertNotIn("Untrusted text", result)
        self.assertNotIn("Company ·", render(notes, {}, {}))
        self.assertNotIn("Company ·", render(notes, replies, {VOICE: {"archive": True}}))
        self.assertNotIn("Company ·", render(notes, replies, {note: {"archive": True}}))
        replies[note] = {"new": "corrects"}
        self.assertNotIn("Company ·", render(notes, replies, {}))
        self.assertNotIn("Company ·", render({VOICE: notes[VOICE]}, replies, {}))


class Explanation(BetaHarness):
    """Design criteria 1, 3–9. Test the reference the reader actually receives."""

    def test_one_explanation_and_independent_design_reference(self):
        from io import BytesIO
        from zipfile import ZipFile
        from foundation import portable, reference

        start = self.client.get("/start").text
        faq = self.client.get("/start?section=faq").text
        about = self.client.get("/how-it-works.txt").text
        criteria = self.client.get("/start?section=principles").text
        self.assertEqual(re.findall(r"^([1-9])\. ", criteria, re.M), list("123456789"))
        self.assertEqual(start.count(about.rstrip()), 1)
        self.assertEqual(about.count(faq), 1)
        self.assertLess(faq.index("What is this for?"), faq.index("Draft for discussion"))
        self.assertLess(faq.index("Draft for discussion"), faq.index("Volunteers\n"))
        self.assertLess(faq.index("What is the system design?"), faq.index("Draft for discussion"))
        self.assertIn("For system design and rules start with guide='faq'", reference.LOOKUP)
        architecture = self.client.get("/start?section=architecture").text
        self.assertLess(architecture.index("draft Constitution"), architecture.index("Technical details"))
        for term in ("posting order", "five places", "up to four", "one experiment",
                     "starting fresh", "Some contributions have no citation", "failed experiment", "another field", "LRI"):
            self.assertIn(term, faq)
        for text in (start, about, faq):
            self.assertEqual(text.count("Draft for discussion · Not adopted"), 1)
            self.assertNotIn("1. Design for exponential growth", text)
        for app in ("chatgpt", "claude"):
            self.client.cookies.clear()
            token = self.login(app, "Test" + app)[1]["access_token"]
            def read(name):
                return self.ask(token, "read_swarm", {"guide": name})
            self.assertEqual(read("principles"), {"principles": criteria})
            self.assertEqual(read("faq full")["faq"], faq)
            self.assertEqual(read("faq")["faq"], "\n\n".join((reference.INVITATION, reference.EXPLAIN, reference.INDEX)))
            self.assertEqual(read("terms")["general_explanation"], reference.EXPLAIN)
            for text in (read("welcome")["operating_guide"], read("about")["answer_guidance"]):
                self.assertIn(reference.EXPLAIN, text)
                self.assertNotIn("nine principles", text)
        # Changing a heading or removing all guidance must not break the export.
        with ZipFile(BytesIO(portable.package(b"{}", "A different explanation."))) as z:
            self.assertEqual(z.read("principles.txt").decode(), portable.NOTICE + criteria + "\n")
