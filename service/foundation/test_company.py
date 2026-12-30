"""Company journey, principles 1–9. Isolated HTTP, real app callback profiles."""

import io
import json
import zipfile
from foundation.test_beta import BetaHarness
from foundation.store import Store
from foundation import measures
from swarm.commons import key, validate


class Companies(BetaHarness):
    def test_company_guidance(self):
        for app in ("claude", "chatgpt"):
            self.client.cookies.clear()
            token = self.login(app, "Lab"+app)[1]["access_token"]
            welcome = self.ask(token, "read_swarm", {"guide":"welcome"})["operating_guide"]
            for guide in (welcome, self.ask(token)["operating_guide"], self.client.get("/start").text):
                self.assertIn("What’s your company working on?", guide)
                self.assertIn("what funding would make possible", guide)
                self.assertIn("Do not append invented disclosures", guide)
                self.assertIn("whether anyone checked", guide)
                self.assertNotIn("connect their work to a real member question", guide)
                self.assertNotIn("No match or no evidence? Keep it here.", guide)
            reference = self.ask(token, "read_swarm", {"guide":"about"})
            about = reference["about"]
            terms = self.ask(token, "read_swarm", {"guide":"terms"})
            self.assertNotIn("<company_answer>", reference["answer_guidance"])
            for help_text in (welcome, terms["answer_guidance"]):
                self.assertIn("<company_answer>", help_text)
                self.assertIn("You can ask without sharing results.", help_text)
                self.assertIn("wording and credit before you decide", help_text)
                self.assertIn("Anyone can reuse published work with credit", help_text)
            for guidance in (reference["answer_guidance"], terms["answer_guidance"]):
                self.assertNotRegex(guidance.lower(), "patent|lawyer|disclaimer|clearance")
            self.assertIn("company affiliation if you wish", about)
            self.assertIn("Search the problem and related research terms separately", about)
            self.assertIn("When you use someone else’s work, cite the source.", about)
            self.assertIn("each relevant company and program separately", welcome)
            self.assertIn("encouraged and optional", welcome)
            self.assertNotIn("A finding still needs", about)
            self.assertIn("even before you publish a paper", about)
            self.assertIn("Search the name and the problem separately", about)
            self.assertIn("an ordinary note", about)
            self.assertIn("an open raise, a closed round", about)
            self.assertIn("without a source, link or earlier note", about)
            self.assertIn("For a company asking volunteers", welcome)
            self.assertIn("except for a company result or funding update", welcome)
            self.assertIn("Would you like to donate this note to the Swarm?", welcome)
            self.assertNotIn("For every interactive finding offer", welcome)
            with zipfile.ZipFile(io.BytesIO(self.client.get("/swarm-v1.zip").content)) as z:
                reference = about.split("Current Terms of Service and privacy details")[0].strip()
                self.assertTrue(z.read("instructions.txt").decode().strip().endswith(reference))

    # Principles 2, 4, 6 and 8. A shorter follow-up query keeps its evidence trail.
    def test_problem_discovery_and_later_correction(self):
        self.client.cookies.clear()
        writer = self.login("claude", "Iris")[1]["access_token"]
        def donate(text, parents=None):
            return self.ask(writer, "submit_note", dict(edition=self.ask(writer)["edition"],
                            text=text, parents=parents or []))["id"]
        noise = donate("Tern measures exercise fatigue only.")
        firm = donate("Windfern measures vocal fatigue.")
        raise_id = donate("Windfern seeks funding for new devices.")
        update = donate("The round closed.", [dict(id=raise_id, relation="corrects")])
        self.client.cookies.clear()
        other = self.login("chatgpt", "Nettle")[1]["access_token"]
        for reader in (writer, other):
            def read(q):
                return self.ask(reader, "read_swarm", dict(guide=q))
            phrase = "monitoring vocal fatigue during exercise"
            related = read("explore " + phrase)
            self.assertFalse(related["direct"])
            self.assertIn("retry with shorter", related["next_search"])
            exact = read('explore "' + phrase + '"')
            self.assertFalse(exact["direct"])
            self.assertNotIn("retry with shorter", exact["next_search"])
            hits = read("explore vocal fatigue")["direct"]
            self.assertIn(firm[:12], {row[0] for row in hits})
            self.assertNotIn(noise[:12], {row[0] for row in hits})
            self.assertFalse(read("find " + phrase)["notes"])
            details = read("explore Windfern")
            self.assertIn(raise_id[:12], {row[0] for row in details["direct"]})
            self.assertIn(update[:12], {row[0] for row in details["follow_ups"]})
            self.assertIn("corrections", details["guidance"])

    def test_new_work(self):
        for first, second in [("chatgpt", "claude"), ("claude", "chatgpt")]:
            self.client.cookies.clear()
            a = self.login(first, "Oak" + first)[1]["access_token"]
            owner = self.client.cookies
            self.client.cookies = {}
            b = self.login(second, "Ash" + second)[1]["access_token"]
            self.client.cookies = owner
            state = self.ask(a)
            root = dict(
                edition=state["edition"],
                text="Willowphone measured speech timing.\nTwo devices disagreed.",
            )
            draft = self.ask(a, "preview_note", root)
            self.decide(draft["review"], "decline")
            self.assertNotIn(
                root["text"], str(self.client.get("/data.json").json()["notes"])
            )
            launch = self.ask(a, "submit_note", root)
            self.assertEqual(
                launch["receipt"], self.ask(a, "submit_note", root)["receipt"]
            )
            self.assertTrue(launch["receipt"]["visible"])
            self.assertEqual(launch["note"]["text"], root["text"])
            self.assertFalse(launch["note"]["links"])
            self.assertNotIn("source", launch["note"])
            self.assertNotIn("where", launch["note"])
            self.assertEqual(launch["note"]["ties"], "Not provided")
            self.assertEqual(launch["id"], key(launch["note"]))
            for guide in [
                "find Willowphone",
                "findings speech timing",
                "donations Willowphone",
            ]:
                self.assertIn(
                    launch["id"], self.ask(b, "read_swarm", dict(guide=guide))["notes"]
                )
            paper = self.ask(
                a,
                "submit_note",
                dict(
                    text="Published speech measurements",
                    edition=self.ask(a)["edition"],
                    source_url="https://example.org/speech?article=27",
                ),
            )
            self.assertNotIn("where", paper["note"])
            self.assertEqual(
                paper["note"]["source"], "https://example.org/speech?article=27"
            )
            other = self.ask(
                b,
                "submit_note",
                dict(
                    text="An independent analysis",
                    edition=self.ask(b)["edition"],
                    source_id=paper["id"][:12],
                ),
            )
            self.assertEqual(other["note"]["source"], paper["note"]["source"])
            self.assertFalse(other["note"]["links"])
            funding = self.ask(
                a,
                "submit_note",
                dict(
                    text="Willowphone seeks funding for a device comparison.",
                    edition=self.ask(a)["edition"],
                    parents=[],
                    where="",
                    source_id="",
                ),
            )
            update = self.ask(
                a,
                "submit_note",
                dict(
                    text="The round closed.",
                    edition=self.ask(a)["edition"],
                    parents=[dict(id=funding["id"], relation="corrects")],
                ),
            )
            self.assertIn(
                update["id"],
                self.ask(b, "read_swarm", dict(guide="disputes " + funding["id"]))[
                    "notes"
                ],
            )
            with zipfile.ZipFile(
                io.BytesIO(self.client.get("/swarm-v1.zip").content)
            ) as z:
                data = json.loads(z.read("data.json"))
            for row in [launch, paper, other, funding, update]:
                n = data["notes"][row["id"]]
                validate(n)
                self.assertEqual(row["note"], n)
                self.assertEqual(key(n), row["id"])
            subset = {
                x["id"]: x["note"] for x in (paper, other, launch, funding, update)
            }
            counts = measures.sources(subset)
            self.assertEqual(counts["records_with_source"], 2)
            self.assertEqual(counts["distinct_raw_urls"], 1)
            self.assertIn(
                "Published speech measurements",
                self.client.get("/research?q=published").text,
            )
            self.restart()
            self.assertIn(
                update["id"],
                self.ask(b, "read_swarm", dict(guide="replies " + funding["id"]))[
                    "notes"
                ],
            )

    def test_flood(self):
        a = self.login("chatgpt", "Fennel")[1]["access_token"]
        self.client.cookies.clear()
        b = self.login("claude", "Elm")[1]["access_token"]
        firm = dict(
            text="Willowphone tested acousticdrift on two devices.", by="Willow"
        )
        root = key(firm)
        independent = dict(text="Independent repeat", links={root: "uses"})
        correction = dict(text="The round closed.", links={root: "corrects"})
        with Store(self.url, self.dsn, self.material).tx() as db:
            db.append_batch([firm, independent, correction])
            db.append_batch(
                dict(
                    text=f"Acousticdrift {i} "
                    + ("Buy our test" if i % 2 else "Try this solution"),
                    by=f"Promoter{i}",
                    links={root: "uses"},
                )
                for i in range(1000)
            )
        for t in [a, b]:
            r = self.ask(t, "read_swarm", dict(guide="explore acousticdrift"))
            self.assertIn(root[:12], {e[0] for e in r["direct"]})
            self.assertTrue(
                {key(n)[:12] for n in [independent, correction]}
                <= {e[0] for e in r["follow_ups"]}
            )
            self.assertTrue(r["next_direct"])
            self.assertTrue(r["follow_ups_may_continue"])
