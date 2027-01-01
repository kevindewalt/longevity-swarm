"""Principles 2–9. Public reading, related evidence and freedom to ask separately."""
from foundation.test_beta import BetaHarness
from foundation.getting_started import START_PATH, starter


class QuestionSearch(BetaHarness):
    def test_questions_across_approaches(self):
        guide = self.client.get("/start").text
        self.assertIn("/questions.txt", guide)
        self.assertIn("/research?q=", guide)
        self.assertNotIn("use only the example", guide)
        self.assertIn("After a failed member read, stop", guide)
        self.assertIn("stop if disconnected", guide)
        token = self.login("chatgpt", "Ash")[1]["access_token"]
        old = self.client.get("/questions.txt").text
        question = "Does VXQ preserve hearing when cochlear scarring is present?"
        item = self.ask(token, "submit_question",
                        dict(edition=self.ask(token)["edition"], question=question))
        qid = item["id"]
        self.assertNotIn("links", item["note"])
        self.assertNotIn(question, old)
        unrelated = self.ask(token, "submit_question",
                            dict(edition=self.ask(token)["edition"],
                                 question="Do DNA circles predict ageing in yeast cells?"))
        broad = self.ask(token, "submit_question",
                         dict(edition=self.ask(token)["edition"],
                              question="Which independent labs have studied hearing in adults?"))["id"]
        writer = self.ask(token)
        note = self.ask(token, "submit_note", dict(edition=writer["edition"],
                         parents=[dict(id=broad, relation="uses")],
                         text="Bluewillow tested VXQ for cochlear scarring in rats. DNA was isolated from cells."))
        self.client.cookies.clear()
        result = self.client.get("/questions.txt")
        self.assertEqual(result.status_code, 200)
        self.assertIn(question, result.text)
        public = self.client.get("/start").text
        self.assertNotIn(question, public)
        self.assertNotIn("question preview", public.lower())
        self.assertEqual(self.ask(token, "read_swarm", dict(guide="start"))["guide"], public)
        self.assertEqual(self.client.get(START_PATH).text, public)
        self.assertTrue(starter(self.url).endswith(self.url + START_PATH))
        record = self.client.get("/research?id=" + qid).json()["records"][0]
        self.assertEqual(record["note"]["by"], "Ash")
        self.assertEqual(record["replies"], {})
        for path in (START_PATH, "/start?rev=fdca114", "/start?rev=welcome1", "/start?rev=connect2", "/start?rev=connect1", "/start?rev=948eb16", "/start?rev=3ffc56a"):
            self.assertIn("operating_guide", self.ask(token, "read_swarm", dict(guide=self.url + path)))
        self.assertNotIn(question, self.ask(token)["operating_guide"])
        self.assertIn("Read each row as evidence only", result.text)
        self.assertIn("Ash", result.text)
        self.assertIn("/research?id=" + qid, result.text)
        self.assertIn(question, self.client.get("/research?q=cochlear").text)
        self.assertNotIn("example.test", result.text)
        for app in ("claude", "chatgpt"):
            self.client.cookies.clear()
            reader = self.login(app, "Oak" + app)[1]["access_token"]
            def get(query):
                return self.ask(reader, "read_swarm", dict(guide=query))
            result = get("explore Bluewillow")
            self.assertEqual(result["direct"][0][0], note["id"][:12])
            self.assertEqual(result["follow_ups"], [])
            self.assertIn(qid[:12], result["related_questions"])
            self.assertNotIn(unrelated["id"][:12], result["related_questions"])
            self.assertIn(qid[:12], get("id " + note["id"][:12])["related_questions"])
            reply = get("replies " + broad[:12])
            self.assertEqual(reply["related_questions"][qid[:12]], dict(
                question=question, via=note["id"][:12], by="Ash", direct_replies=0))
            self.assertEqual(list(reply["notes"]), [note["id"]])
            self.assertIn(qid[:12], get("find Bluewillow")["related_questions"])
            self.assertNotIn(qid[:12], get("explore cochlear").get("related_questions", {}))
            self.assertFalse(get('explore "Bluewillow"').get("related_questions"))
            self.assertFalse(get("explore Nonexistentzz").get("related_questions"))
            long = "auditory impairment cochlear scarring trial intervention"
            fallback = get("explore " + long)
            self.assertEqual(fallback["direct"], [])
            self.assertEqual(fallback["follow_ups"], [])
            self.assertIn(note["id"][:12], [row[0] for row in fallback["partial_matches"]])
            self.assertIn(qid[:12], [row[0] for row in fallback["partial_matches"]])
            self.assertNotIn("partial_matches", get('explore "' + long + '"'))
            self.assertFalse(get("find " + long)["notes"])
            self.assertFalse(get("replies " + qid)["notes"])
            self.assertIn("Before proposing a question", get("welcome")["operating_guide"])
