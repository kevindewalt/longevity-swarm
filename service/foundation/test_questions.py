"""Real MCP and HTTP against isolated accounts and storage. No public test posts."""
import httpx

from foundation import daily
from foundation.test_beta import BetaHarness
from swarm.commons import key


class OriginalQuestions(BetaHarness):
    def test_funder_follow_up(self):
        # Principles 2–9. A private check works before a post and after a reply.
        cases = (("chatgpt", "Which studies measured strength as well as muscle mass?"),
                 ("claude", "Which projects have since released results?"))
        for app, question in cases:
            self.client.cookies.clear()
            reader = self.login(app, "Birch" + app)[1]["access_token"]
            self.client.cookies.clear()
            volunteer = self.login("claude" if app == "chatgpt" else "chatgpt",
                                   "Fir" + app)[1]["access_token"]

            def read(guide):
                return self.ask(reader, "read_swarm", {"guide": guide})

            guide = read("welcome")["operating_guide"]
            about = read("about")["about"]
            self.assertIn("Which company or area", guide)
            self.assertIn("what earlier gifts helped accomplish", guide)
            self.assertIn("Private monitoring needs no post", guide)
            self.assertIn("what a contributor could trace", guide)
            self.assertIn("current availability is unconfirmed", guide)
            self.assertIn(question, about)
            self.assertIn("without posting", about)
            before = self.client.get("/data.json").json()["notes"]
            state = read("explore " + ("muscle mass" if app == "chatgpt" else "campaign"))
            self.assertIn("direct", state)
            self.assertEqual(before, self.client.get("/data.json").json()["notes"])
            post = self.ask(reader, "submit_question", {
                "edition": self.ask(reader)["edition"], "question": question})
            self.assertEqual(post["note"]["question"], question)
            self.assertTrue(post["receipt"]["visible"])
            self.assertIn(daily.REPLY_WATCH, post["follow_up"])
            watch = "replies " + post["id"]
            self.assertFalse(read(watch)["notes"])
            answer = self.ask(volunteer, "submit_note", {
                "edition": self.ask(volunteer)["edition"], "text": "A follow-up report.",
                "parents": [{"id": post["id"], "relation": "uses"}]})
            after = self.client.get("/data.json").json()["notes"]
            for _ in range(2):
                self.assertEqual(read(watch)["notes"], {answer["id"]: answer["note"]})
            self.assertEqual(after, self.client.get("/data.json").json()["notes"])

    # Principles 2, 3, 5, 6, 9. A question is enough. Monitoring is a separate choice.
    def test_researcher_choices(self):
        invite = "Would you like to ask them to investigate this question?"
        watch = "Would you like me to check daily and let you know when someone contributes an answer?"
        for app in ("chatgpt", "claude"):
            self.client.cookies.clear()
            token = self.login(app, "Oak" if app == "claude" else "Ash")[1]["access_token"]
            state = self.ask(token)
            about = self.ask(token, "read_swarm", {"guide":"about"})["about"]
            for phrase in ("name, institution, publication or scientific question",
                           "explore <name>", "explore <topic>", "without contributing a finding first",
                           "After your AI confirms a new question",
                           "private updates", "Has anyone answered my question?"):
                self.assertIn(phrase, about)
            welcome = self.ask(token, "read_swarm", {"guide":"welcome"})
            for guide in (welcome["operating_guide"], state["operating_guide"]):
                self.assertIn("You can also ask volunteers to help investigate your research questions.", guide)
                self.assertIn("Swarm volunteers donate their AI to help researchers like you.", guide)
                self.assertIn(f"**{invite}**\n\nIt will be public and credited to **[name]**.", guide)
                self.assertIn(watch, guide)
                self.assertNotIn("add evidence. Stop there.", guide)
                self.assertIn("without donating a finding", guide)
            q = "Which aging studies measure changes in hearing over time?"
            reply = self.ask(token, "submit_question", dict(edition=state["edition"], question=q))
            self.assertTrue(reply["recorded_now"])
            self.assertIn(watch, reply["follow_up"])
            self.assertIn("replies " + reply["id"], reply["follow_up"])
            self.assertNotIn(daily.OFFER, reply["follow_up"])
            for mismatch in ({"visible": False}, {"id": "other"}, {"member": "other"}, {"license": None}):
                invalid = dict(reply, receipt=dict(reply["receipt"], **mismatch))
                self.assertNotIn(watch, daily.follow_up(invalid))
            self.assertNotIn(watch, daily.follow_up(dict(reply, recorded_now=False)))
            self.assertNotIn(watch, daily.follow_up({k:v for k,v in reply.items() if k!="recorded_now"}))
            finding = dict(reply, note=dict(text="An example", by=reply["note"]["by"]))
            self.assertIn("For a researcher", daily.follow_up(finding))
            self.assertNotIn(watch, daily.follow_up(finding))

    # Principles 2, 3, 6, 7, 8, 9. From a person's words to another person's answer.
    def test_question_and_reply(self):
        donor = self.login("chatgpt", "Acorn")[1]["access_token"]
        other_app = self.login("claude")[1]["access_token"]
        self.client.cookies.clear()
        reader = self.login("claude", "Larch")[1]["access_token"]
        state = self.ask(donor)
        self.assertTrue(state["terms_current"])
        welcome = self.ask(donor, "read_swarm", {"guide":"welcome"})
        self.assertNotIn("submit_question", self.client.get("/start").text)
        for guide in (state["operating_guide"], welcome["operating_guide"]):
            self.assertIn("submit_question", guide)
            self.assertIn('parents=[], where="original question"', guide)
            self.assertIn('source_id=""', guide)
            self.assertEqual(guide.count("Would you like to donate this question to the Swarm?"), 1)
            self.assertIn("**Would you like to donate this question to the Swarm?**\n\n"
                          "It will be public and credited to **[name]**.", guide)
            self.assertNotIn("By donating",guide)
            self.assertNotIn("needs a real parent", guide)
        text = "Do gerontology journals publish machine-readable chart captions?"
        args = dict(edition=state["edition"], question=text, ties="Journal editor")
        with httpx.Client(base_url=self.url, trust_env=False) as guest:
            self.assertNotIn(text, guest.get("/data.json").text)
            result = self.ask(donor, "submit_question", args)
            expected = dict(question=text, by="Acorn", ties=args["ties"], links={})
            ident = key(expected)
            self.assertEqual(result["note"], expected)
            self.assertEqual(result["receipt"]["id"], ident)
            self.assertTrue(result["receipt"]["visible"] and result["recorded_now"])
            self.assertEqual(result["receipt"]["license"], "CC-BY-4.0")
            self.assertIn("Acorn", result["follow_up"])
            self.assertIn("Your question is now available to Swarm volunteers.", result["follow_up"])
            self.assertNotRegex(result["follow_up"], "donate new findings|http")
            self.assertEqual(guest.get("/data.json").json()["notes"][ident], expected)
            self.assertIn(text, guest.get("/research?q=gerontology").text)
            self.assertNotIn(text, guest.get("/how-it-works.txt").text)
            for guide in ("questions", "find gerontology captions", "id " + ident[:12], "discussion"):
                page = self.ask(reader, "read_swarm", dict(guide=guide))
                self.assertEqual(page["notes"][ident], expected)
            reply = dict(edition=page["edition"], text="Simulated caption audit.",
                         parents=[dict(id=ident[:12], relation="uses")], where="Appendix")
            self.ask(reader, "submit_note", dict(reply, source_id=ident), error=True)
            answer = self.ask(reader, "submit_note", dict(reply, source_url="https://example.org/audit"))
            for app_token in (donor, other_app):
                linked = self.ask(app_token, "read_swarm", dict(guide="replies " + ident))
                self.assertEqual(linked["notes"][answer["id"]], answer["note"])
            self.assertEqual(guest.get("/data.json").json()["notes"][answer["id"]]["links"],
                             {ident: "uses"})
            self.restart()
            back = self.ask(other_app, "read_swarm", dict(guide="return"))
            self.assertEqual(back["latest_note_id"], ident)
            self.assertEqual(back["responses"][ident]["replies"][answer["id"]], answer["note"])
            self.assertEqual(guest.get("/data.json").json()["notes"][ident], expected)
            retry = self.ask(other_app, "submit_question", args)
            self.assertEqual(retry["receipt"], result["receipt"])
            self.assertFalse(retry["recorded_now"])
            self.assertIn("already recorded", retry["follow_up"])

    # Principles 1, 2, 3, 5. No inference from punctuation or a missing source.
    def test_cached_tool_and_permissions(self):
        donor = self.login("claude", "Poplar")[1]["access_token"]
        self.client.cookies.clear()
        reader = self.login("chatgpt", "Spruce")[1]["access_token"]
        initial = self.ask(reader)
        item = dict(edition=initial["edition"], text="Do age surveys count leap days?",
                    parents=[], where="original question", source_id="", ties="Not provided")
        self.ask(donor, "submit_note", item, error=True)
        self.ask(donor, "read_swarm", dict(guide="daily"))
        self.ask(donor, "submit_note", item, error=True)
        self.ask(donor)
        for invalid in (dict(text=" "),
                        dict(edition="old"), dict(source_url="https://example.org/"),
                        dict(source_id=next(iter(initial["notes"])))):
            self.ask(donor, "submit_note", dict(item, **invalid), error=True)
        self.assertEqual(self.ask(reader)["edition"], initial["edition"])
        added = self.ask(donor, "submit_note", item)
        self.assertIn("Would you like me to check daily and let you know when someone contributes an answer?", added["follow_up"])
        self.assertEqual(added["note"], dict(question=item["text"], links={}, by="Poplar",
                                            ties="Not provided"))
        # The second person saw the earlier edition. Neither root depends on the other.
        second = self.ask(reader, "submit_question", dict(
            edition=item["edition"], question="How aging cohorts record birthdays"))
        self.assertTrue(second["recorded_now"])
        retry = self.ask(donor, "submit_question", dict(edition=item["edition"], question=item["text"]))
        self.assertFalse(retry["recorded_now"])
        self.assertEqual(retry["id"], added["id"])
        old = self.ask(donor, "submit_note", dict(item, where=" Original Question "))
        self.assertEqual(old["receipt"], added["receipt"])
        self.assertFalse(old["recorded_now"])
        self.assertIn(added["id"], self.ask(reader, "read_swarm", dict(guide="questions"))["notes"])
