"""Principles 2, 3, 5, 6, 8 and 9. Operator feedback never joins the public record."""
import io
import json
import zipfile

from foundation.store import Store
from foundation.test_beta import BetaHarness


class PrivateFeedback(BetaHarness):
    def test_feedback_in_both_apps(self):
        tokens = {}
        for app in ("chatgpt", "claude"):
            self.client.cookies.clear()
            tokens[app] = self.login(app, "Birch" + app)[1]["access_token"]
        store = Store(self.url, self.dsn, self.material)
        legacy = dict(app="claude", message="Earlier message", at=1000)
        with store.tx() as db:
            db.put("feedback", "old", legacy)
            for app in tokens:
                db.put("mailbox", "Birch" + app, app + "@example.test")
        public = self.client.get("/data.json").content
        help_text = self.client.get("/help.txt").text
        self.assertIn("Refresh tools if shown", help_text)
        self.assertIn("If delivery is uncertain", help_text)
        self.assertNotIn("Refresh tools", self.client.get("/welcome?app=chatgpt").text)
        before = self.op()["edition"]
        expected = {}
        for app, token in tokens.items():
            message = f"SwarmInboxCanary {app} — I could not find my paper.\nPlease keep this private."
            result = self.ask(token, "send_feedback", {"message": message})
            self.assertEqual(set(result), {"received", "feedback_id", "visibility"})
            self.assertIs(result["received"], True)
            self.assertIn("private", result["visibility"].lower())
            self.assertNotIn(message, json.dumps(result, ensure_ascii=False))
            expected[result["feedback_id"]] = (app, message)
        self.assertEqual(len(expected), 2)
        self.ask(tokens["claude"], "send_feedback", {"message": "  "}, error=True)
        self.assertEqual(before, self.op()["edition"])
        self.assertNotIn("SwarmInboxCanary", json.dumps(self.op()))
        self.assertEqual(self.client.post("/operator", json={"action": "feedback"}).status_code, 403)
        self.assertEqual(self.client.post("/operator", headers={
            "Authorization": "Bearer " + tokens["chatgpt"]}, json={"action": "feedback"}).status_code, 403)
        self.assertEqual(self.op("feedback", "Birchclaude", status=409), {})
        self.restart()
        records = self.op("feedback")["feedback"]
        self.assertEqual(records.pop("old"), legacy)
        self.assertEqual(records.keys(), expected.keys())
        for ident, row in records.items():
            self.assertEqual(set(row), {"message", "app", "at", "swarm_name"})
            self.assertEqual((row["app"], row["message"]), expected[ident])
            self.assertIsInstance(row["at"], int)
            self.assertEqual(row["swarm_name"], "Birch" + row["app"])
            with store.tx() as db:
                self.assertEqual(db.get("mailbox", row["swarm_name"]), row["app"] + "@example.test")
        records["old"] = legacy
        for guide in (help_text, self.client.get("/start").text):
            self.assertIn("your Swarm name so we can follow up", guide)
            self.assertNotIn("doesn’t attach your name", guide)
        for token in tokens.values():
            self.ask(token, "read_swarm", {"guide": "feedback"}, error=True)
            self.assertNotIn("SwarmInboxCanary", json.dumps(self.ask(token, "check_receipt")))
            # Queries are echoed in the view. Check the results, not the echoed search term.
            matches = self.ask(token, "read_swarm", {"guide": "find SwarmInboxCanary"})
            self.assertEqual(matches["returned"], 0)
            self.assertEqual(matches["notes"], {})
            for query in ("all", "mine", "return", "about", "welcome"):
                result = self.ask(token, "read_swarm", {"guide": query})
                self.assertNotIn("SwarmInboxCanary", json.dumps(result))
                if query in ("about", "welcome"):
                    self.assertIn("send_feedback", json.dumps(result))
        self.assertEqual(public, self.client.get("/data.json").content)
        for path in ("/research?q=paper", "/questions.txt", "/help.txt", "/start",
                     "/how-it-works.txt", "/stats.json"):
            self.assertNotIn("SwarmInboxCanary", self.client.get(path).text)
        with zipfile.ZipFile(io.BytesIO(self.client.get("/swarm-v1.zip").content)) as archive:
            for name in archive.namelist():
                self.assertNotIn(b"SwarmInboxCanary", archive.read(name))
        self.assertNotIn(b"SwarmInboxCanary", self.dsn.read_bytes())
        request = dict(jsonrpc="2.0", id=1, method="tools/call",
                       params=dict(name="send_feedback", arguments=dict(message="Unauthorized")))
        self.assertEqual(self.client.post("/mcp", json=request).status_code, 401)
        self.op("disable", "Birchclaude")
        self.assertEqual(self.client.post("/mcp", json=request, headers={
            "Authorization": "Bearer " + tokens["claude"]}).status_code, 401)
        self.assertEqual(records, self.op("feedback")["feedback"])
