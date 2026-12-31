"""Principles 1 through 9. Fictional evidence only. No external writes."""

import secrets
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from starlette.testclient import TestClient

from foundation import integrity, knowledge, metrics, participation, rescue, search
from foundation.store import Store
from foundation.test_beta import BetaHarness
from swarm.commons import key


class Clients(BetaHarness):
    def test_institution_leads_and_outside_citations(self):
        # Principles 2, 3, 4, 6 and 7. Retrieval supplies leads. The reader chooses.
        s = Store(self.url, self.dsn, self.material)
        source = {"source": "https://example.org", "where": "p. 1"}
        prior = dict(source, text="Check the existing cohort before recruiting.")
        acronym = {"text": "LRI pilot", "links": {key(prior): "uses"}}
        full = dict(source, text="Lifespan Research Institute pilot")
        both = dict(source, text="Lifespan Research Institute (LRI) report")
        follow = {"text": "An independent replication", "links": {key(acronym): "uses"}}
        with s.tx() as db:
            db.append_batch(dict(source, text=f"LRI archive paper {i}") for i in range(50))
            db.append_batch([prior, acronym, full, both, follow])
        for app, name in (("chatgpt", "Ivy"), ("claude", "Ash")):
            self.client.cookies.clear()
            token = self.login(app, name)[1]["access_token"]
            def read(term):
                return self.ask(token, "read_swarm", {"guide": "explore " + term})
            for term in ("Lifespan Research Institute", "lri", "Lifespan Research Institute (LRI)"):
                data = read(term)
                hits = {r[0]: r for r in data["direct"]}
                self.assertIn(key(acronym)[:12], hits)
                self.assertIn(key(full)[:12], hits)
                self.assertEqual(len(hits), len(data["direct"]))
                self.assertIn(key(both)[:12], hits)
                self.assertIn("uses " + key(prior)[:12], hits[key(acronym)[:12]])
                self.assertIn(key(follow)[:12], [r[0] for r in data["follow_ups"]])
                self.assertIn("LRI", data["institution"]["matches"])
                self.assertIn("Lifespan Research Institute", data["institution"]["matches"])
                pages = data["institution"]["next_by_name"]
                self.assertIsNone(pages["Lifespan Research Institute"])
                self.assertTrue(pages["LRI"].endswith("find LRI"))
                more = self.ask(token, "read_swarm", {"guide": pages["LRI"]})
                self.assertTrue(more["notes"])
                self.assertFalse(set(hits).intersection(i[:12] for i in more["notes"]))
                self.assertIn("existing data", data["guidance"])
                self.assertIn("Verify the measures, population and outcomes", data["guidance"])
                self.assertIn("narrower question", data["guidance"])
                self.assertIn("explore <topic>", data["next_search"])
                self.assertIn("Skip this step for a topic search", data["next_search"])
            for term in ('"LRI"', "LRI pilot", "LRIx"):
                self.assertNotIn("institution", read(term))
            self.assertNotIn(key(full)[:12], [r[0] for r in read('"LRI"')["direct"]])
            self.assertNotIn(key(acronym), self.ask(token, "read_swarm", {
                "guide": "find Lifespan Research Institute"})["notes"])

    def test_researcher_looks_beyond_name_matches(self):
        a = self.login("chatgpt", "Hazel")[1]["access_token"]
        self.client.cookies.clear()
        b = self.login("claude", "Larch")[1]["access_token"]
        s = Store(self.url, self.dsn, self.material)
        anchor = {"text": "Vale proposed a test at Delta Institute.", "source": "https://example.org", "where": "p. 1"}
        question = {"question": "Is calibration stable?", "links": {key(anchor): "uses"}}
        answer = {"text": "Second cohort", "links": {key(question): "uses"}}
        follow = {"text": "Later analysis", "links": {key(answer): "uses"}}
        issue = {"text": "Inconsistent data", "links": {key(follow): "challenges"}}
        old = {"text": "Retired result", "links": {key(anchor): "uses"}}
        with s.tx() as db:
            db.append_batch([anchor, question, answer, follow, issue, old])
            search.apply_context(db, {key(old): {"archive": True}})
            db.append_batch({"text": f"Vale wrote paper {i}", "source": "https://example.org", "where": "p. 2"} for i in range(19))
        for token in (a, b):
            def ask(guide):
                return self.ask(token, "read_swarm", {"guide": guide})
            for term in ("Vale", "Delta Institute"):
                data = ask("explore " + term)
                self.assertIn(key(anchor)[:12], {r[0] for r in data["direct"]})
                self.assertEqual([r[0] for r in data["follow_ups"]],
                                 [key(x)[:12] for x in (question, answer, follow, issue)])
                self.assertEqual(data["follow_ups"][-1][-1], "challenges " + key(follow)[:12])
                self.assertNotIn("your_credit", data)
            self.assertFalse(ask("explore Unrelatedzz")["direct"])

    def test_cross_client_discovery(self):
        a = self.login("chatgpt", "Dawn")[1]["access_token"]
        self.client.cookies.clear()
        b = self.login("claude", "Grove")[1]["access_token"]

        def read(t, g):
            return self.ask(t, "read_swarm", {"guide": g})

        s = Store(self.url, self.dsn, self.material)
        anchor = {"question": "Which test captures a spectral outlier?"}
        old = {"text": "Imported spectral comparison", "links": {key(anchor): "uses"}}
        private = {
            "text": "Spectral unprojected result",
            "links": {key(anchor): "uses"},
        }
        with s.tx() as db:
            db.append_batch([anchor, old, private])
            search.apply_context(db, {key(old): {"findings": True}})
        q = self.ask(
            a,
            "submit_question",
            {
                "edition": read(a, "connected")["edition"],
                "question": "Spectral follow-up question?",
            },
        )
        result = self.ask(
            a,
            "submit_note",
            {
                "edition": read(a, "connected")["edition"],
                "text": "Spectral evidence in the second cohort.",
                "parents": [{"id": key(anchor), "relation": "uses"}],
                "where": "Table two",
                "source_url": "https://example.org/second",
            },
        )
        for token in [a, b]:
            data = read(token, "findings spectral")
            self.assertEqual(set(data["notes"]), {result["id"], key(old)})
            self.assertEqual(data["search_scope"]["donated_ids"], [result["id"]])
            self.assertEqual(
                list(read(token, "summaries spectral")["notes"]), [key(old)]
            )
            self.assertEqual(
                list(read(token, "donations spectral")["notes"]), [result["id"]]
            )
            self.assertIn(q["id"], read(token, "find spectral")["notes"])
            self.assertEqual(
                read(token, "findings nonexistent")["search_scope"]["broader_search"],
                "find nonexistent",
            )
            self.assertNotIn(q["id"], read(token, "donations")["notes"])
        with s.tx() as db:
            search.rebuild(db)
        self.assertIn(result["id"], read(b, "findings spectral")["notes"])

    def test_page_boundary_is_stable_across_imports_and_new_donations(self):
        token = self.login("claude", "Acorn")[1]["access_token"]
        store = Store(self.url, self.dsn, self.material)

        def page(g):
            return self.ask(token, "read_swarm", {"guide": g})

        def item(i):
            return {
                "text": "Qtest chronicle " + str(i),
                "source": "https://example.org/p",
                "where": "Table",
                "by": "Acorn",
                "links": {},
            }

        entries = [item(i) for i in range(43)]
        with store.tx() as db:
            db.append_batch(entries)
            search.apply_context(db, {key(n): {"findings": True} for n in entries[::2]})
            for n in entries[1::2]:
                db.put("public", key(n), n)
        result = page("findings Qtest")
        ids = list(result["notes"])
        with store.tx() as db:
            n = item(44)
            db.append_batch([n])
            db.put("public", key(n), n)
        while result["next"]:
            result = page(result["next"])
            ids.extend(result["notes"])
        self.assertEqual(ids, [key(n) for n in reversed(entries)])
        self.assertEqual(next(iter(page("findings Qtest")["notes"])), key(n))

    def test_disputed_correction_and_buried_caveat(self):
        t = self.login("chatgpt", "Willow")[1]["access_token"]
        s = Store(self.url, self.dsn, self.material)

        def read(g):
            return self.ask(t, "read_swarm", {"guide": g})

        q = {"question": "When does the comparison hold?"}

        def reply(parent, text, relation="uses"):
            return {"text": text, "by": "Spruce", "links": {key(parent): relation}}

        a = reply(q, "First reading")
        b = reply(a, "Derived finding")
        c = reply(b, "Further inference")
        warning = reply(
            a, "Withhold this estimate pending confirmation of the interval."
        )
        wrong = reply(a, "The sign should be reversed", "corrects")
        rebuttal = reply(wrong, "Check the original units", "challenges")
        hidden = reply(a, "Table subgroup excluded baseline cases.")
        with s.tx() as db:
            db.append_batch([q, a, b, c, warning, wrong, rebuttal, hidden])
            db.append_batch(reply(a, "Repeated report " + str(i)) for i in range(200))
        derived = read("id " + key(c)[:12])
        self.assertIn("Attribute advice and cautions to their authors", derived["search_help"])
        root = derived["evidence_trail"]
        self.assertEqual(root["records"][key(warning)]["by"], "Spruce")
        self.assertTrue(
            {key(n) for n in (a, b, warning, wrong, rebuttal)} <= root["records"].keys()
        )
        preview = read("id " + key(a))["prior_work"][key(a)]
        self.assertEqual(preview["evidence"]["reply_count"], 204)
        self.assertEqual(preview["evidence"]["word_match"], key(warning))
        self.assertIn(key(wrong), read(preview["evidence"]["all_disputes"])["notes"])
        self.assertIn(
            key(hidden), read("within " + key(a) + " baseline subgroup")["notes"]
        )
        self.assertIn(key(rebuttal), read("disputes " + key(wrong))["notes"])
        self.assertTrue(preview["more_replies"])

    def test_private_details_not_in_public_response(self):
        self.assertEqual(
            set(self.client.get("/integrity").json()), {"ok", "checked_at"}
        )
        self.assertIn("issues", self.op("integrity", None, None))


class Drill(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        args = ("https://example.test", self.folder / "main", secrets.token_hex(32))
        self.journal = self.folder / "journal"
        with Store(*args).tx() as db:
            edition = db.head()["edition"]
            target = next(iter(db.all("note")))
        self.args = args
        self.host = Store(
            *args, journal=self.journal, maintenance="enable", expected=edition
        )
        self.copy = self.folder / "copy"
        shutil.copyfile(args[1], self.copy)
        self.original = edition
        with self.host.tx() as db:
            actor = {"member": "Spruce", "app": "claude", "client": "test"}
            actor["terms"] = participation.accept(db, "Spruce", "claude", "connect")
            edition = knowledge.read(db, actor)["edition"]
            self.result = knowledge.submit(
                db,
                actor,
                edition,
                "Fictional evidence",
                [SimpleNamespace(id=target, relation="uses")],
                "",
                "Page one",
                "None",
                "https://example.org/public",
            )
        self.t = self.result["receipt"]["at"]
        metrics.close(self.host, self.t)
        self.monitor = integrity.Monitor(self.host)
        self.assertTrue(self.monitor.check(self.t)["ok"])

    def test_lost_receipt_and_stale_day(self):
        self.assertFalse(self.monitor.status(self.t + 300)["ok"])
        tomorrow = (self.t // 86400 + 1) * 86400
        self.assertIn("close_overdue", self.monitor.check(tomorrow + 180)["issues"])
        metrics.close(self.host, tomorrow + 181)
        self.assertTrue(self.monitor.check(tomorrow + 182)["ok"])
        with self.host.tx() as db:
            db.run("DELETE FROM private_beta WHERE kind='receipt'")
            db.head()
        self.assertFalse(self.monitor.check(tomorrow + 183)["ok"])
        with self.host.tx() as db, self.assertRaises(ValueError):
            integrity.reconcile(db, tomorrow + 184, full=True)

    def test_isolated_copy_and_remote_alarm(self):
        from foundation import feedback
        with self.host.tx() as db:
            before = metrics.read_facts(db, self.t)
            feedback_id = feedback.receive(db, dict(app="claude", member="Cedar"), "Private recovery example")["feedback_id"]
            self.assertEqual(before, metrics.read_facts(db, self.t))
        self.assertNotIn(b"Private recovery example", self.journal.read_bytes())
        origin, original, material = self.args
        side = self.folder / "log-copy"
        shutil.copyfile(self.journal, side)
        with self.assertRaises(ValueError):
            rescue.recover(origin, self.copy, material, side, self.original, original)
        rescue.contain(side)
        with self.assertRaises(ValueError):
            rescue.recover(origin, original, material, side, self.original, original)
        result = rescue.recover(
            origin, self.copy, material, side, self.original, original
        )
        self.assertTrue(result["contained"])
        self.assertEqual(result["receipts"], 1)
        self.assertEqual(result["issues"], [])
        restored = Store(origin, self.copy, material, journal=side)
        with restored.tx() as db:
            self.assertEqual(db.all("public"), {self.result["id"]: self.result["note"]})
            self.assertEqual(db.get("feedback", feedback_id)["message"], "Private recovery example")
            self.assertEqual(db.get("feedback", feedback_id)["swarm_name"], "Cedar")

        def fetch(url, timeout):
            return httpx.Response(
                200, json=self.monitor.status(self.t), request=httpx.Request("GET", url)
            )

        self.assertTrue(rescue.probe(origin, fetch=fetch, at=self.t))
        with self.assertRaises(ValueError):
            rescue.probe(origin, fetch=fetch, at=self.t + 300)
        with self.host.tx() as db:
            db.run("DELETE FROM private_beta WHERE kind='receipt'")
        self.monitor.check(self.t)
        with self.assertRaises(ValueError):
            rescue.probe(origin, fetch=fetch, at=self.t)

    def test_containment_persists_across_processes(self):
        async def fixture(scope, receive, send):
            await integrity.PlainTextResponse("CANARY")(scope, receive, send)

        file = integrity.hold_path(self.journal)
        client = TestClient(integrity.Containment(fixture, self.journal))
        self.assertEqual(client.get("/data.json").text, "CANARY")
        file.touch()
        for c in (client, TestClient(integrity.Containment(fixture, self.journal))):
            for path in (
                "/",
                "/mcp",
                "/data.json",
                "/credits-v1.json",
                "/notes.json",
                "/questions.txt",
                "/research?q=canary",
                "/research?id=canary",
                "/stats.json",
                "/research",
                "/how-it-works.txt",
                "/swarm-v1.zip",
                "/operator",
                "/integrity",
            ):
                for method in ("GET", "POST"):
                    r = c.request(method, path)
                    self.assertEqual(r.status_code, 503)
                    self.assertNotIn("CANARY", r.text)
        self.assertFalse(self.monitor.check(self.t)["ok"])
