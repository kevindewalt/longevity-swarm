"""Two real SDK clients and separate simulated browsers, no external traffic."""

import base64
import hashlib
import json
import re
import secrets
import socket
import tempfile
import threading
import unittest
import time
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import uvicorn

from connector.test_service import CALLBACKS, Harness
from foundation.server import STAGE, build, operating_guide
from foundation.domains import endpoint


class BetaHarness(Harness):
    access_seconds = 60
    tools = Harness.tools | {"submit_note", "submit_question", "send_feedback", "disconnect_all_apps"}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.dsn = Path(cls.tmp.name) / "beta.sqlite"
        cls.material = secrets.token_urlsafe(36)
        super().setUpClass()

    @classmethod
    def start(cls, port):
        sock = socket.socket()
        # Reopen the same test origin after a forced process exit.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        cls.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        cls.app = build(
            cls.url,
            base64.b64encode(cls.key.public_key().public_bytes_raw()),
            cls.dsn,
            cls.material,
            ttl=cls.access_seconds,
            deliver=getattr(cls, "deliver", None),
            invite=getattr(cls, "invite", None),
        )
        cls.server = uvicorn.Server(
            uvicorn.Config(cls.app, log_level="error", access_log=False)
        )
        cls.thread = threading.Thread(
            target=cls.server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        cls.thread.start()
        for _ in range(150):
            if cls.server.started:
                break
            time.sleep(0.02)
        cls.client = httpx.Client(base_url=cls.url, trust_env=False)

    def restart(self):
        port = urlsplit(self.url).port
        type(self).tearDownClass()
        type(self).start(port)

    def setUp(self):
        self.client.cookies.clear()

    def register_app(self, app):
        cb = CALLBACKS[app]
        r = self.client.post(
            "/register",
            json={
                "client_name": "Beta",
                "redirect_uris": [cb],
                "token_endpoint_auth_method": "none",
                "scope": "swarm",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
            },
        )
        self.assertEqual(r.status_code, 201, r.text[:150])
        return r.json()["client_id"]

    def login(self, app, member=None, admission=None, *, existing=None):
        cb = CALLBACKS[app]
        cid = existing or self.register_app(app)
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        params = {"client_id": cid, "redirect_uri": cb, "resource": endpoint(self.url)}
        r = self.client.get(
            "/authorize",
            params=dict(
                params,
                response_type="code",
                scope="swarm",
                state="beta",
                code_challenge_method="S256",
                code_challenge=challenge,
            ),
        )
        link = r.headers["location"]
        if admission:
            admission(link)
        elif member:
            self.assertEqual(self.post(link, {}).status_code, 403)
            self.op("pair", member, link.split("/")[-1])
        if not admission:
            self.assertIn("Connect", self.client.get(link).text)
        screen = self.client.get(link).text
        version = re.search('name="terms" value="([0-9a-f]+)"', screen)[1]
        r = self.post(link, dict(step="connect", terms=version))
        self.assertTrue(r.headers["location"].startswith(cb + "?"))
        code = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
        body = dict(
            params, code=code, code_verifier=verifier, grant_type="authorization_code"
        )
        r = self.client.post("/token", data=body)
        self.assertEqual(r.status_code, 200, r.text[:90])
        self.assertGreaterEqual(self.client.post("/token", data=body).status_code, 400)
        return cid, r.json()

    def post(self, link, data):
        return self.client.post(link, data=data, headers={"Origin": self.url})

    def decide(self, link, choice, status=200):
        r = self.client.get(link)
        self.assertEqual(r.headers["referrer-policy"], "same-origin")
        fields = dict(re.findall('name="(nonce|digest)" value="([a-f0-9]+)"', r.text))
        self.assertEqual(len(fields), 2)
        if choice == "share":
            fields["terms"] = re.search('name="terms" value="([0-9a-f]+)"', r.text)[1]
        fields["choice"] = choice
        self.assertEqual(self.client.post(link, data=fields).status_code, 403)
        result = self.post(link, fields)
        self.assertEqual(result.status_code, status)
        if status == 200 and choice == "share":
            self.assertIn("Shared as", result.text)
            self.assertNotIn('/research?id=', result.text)
            self.assertIn("Copy daily request", result.text)
            self.assertIn("Thank you for donating your AI", result.text)
        elif choice in ("remember", "decline"):
            self.assertNotIn("Shared as", result.text)
        return fields


class VariantSearch(BetaHarness):
    def test_word_forms_paging_and_direct_challenges(self):
        # Easier discovery without automatic trust, double counting or lost history.
        from foundation.store import Store
        from foundation import search
        from swarm.commons import key

        _, client = self.login("claude", "VariantReader")
        def read(view):
            return self.ask(client["access_token"], "read_swarm", {"guide": view})

        def note(text, **extra):
            return dict(text=text, by="Reviewer", source="https://example.test/source",
                        where="Results", **extra)

        dbs = Store(self.url, self.dsn, self.material)
        phrases = ("calorie restriction", "caloric restriction", "calorie caloric restriction")
        examples = [note(f"case{i} {phrases[i % 3]}") for i in range(40)]
        target = key(examples[0])
        correction = note("Different endpoint", links={target: "corrects"})
        challenge = note("Duplicate sample", links={target: "challenges"})
        citations = [note(f"Other use {j}", links={target: "uses"}) for j in range(50)]
        old = note("retired caloric restriction", links={target: "corrects"})
        misc = [note("calorimetry restriction"), note("CR restriction"), note("dietary restriction"),
                note("ageing fibrotic mice"), note("organism ageing"), note("mouse aging fibrosis")]
        with dbs.tx() as db:
            db.append_batch(examples + misc + [old, correction, challenge] + citations)
            search.apply_context(db, {target: dict(findings=True), key(examples[1]): dict(findings=True),
                                      key(old): dict(archive=True), key(challenge): dict(caution="Disputed")})
        first = read("find calorie restriction")
        self.assertEqual(set(first["matched_forms"]["calorie"]), {"calorie", "calories", "caloric"})
        self.assertEqual(set(first["recent_challenges"]), {key(correction), key(challenge)})
        self.assertEqual(first["reading_context"][key(challenge)]["caution"], "Disputed")
        self.assertEqual(first["recent_challenges"], read("id "+target[:12])["recent_challenges"])
        with dbs.tx() as db:
            db.append_batch([note("late caloric restriction")])
        seen = list(first["notes"])
        while first["next"]:
            first = read(first["next"])
            seen.extend(first["notes"])
        self.assertEqual(seen, list(map(key, reversed(examples))))
        for word in ("calorie", "caloric"):
            self.assertEqual(set(read("findings "+word+" restriction")["notes"]), {target, key(examples[1])})
        exact = read('findings "calorie restriction"')
        self.assertEqual(list(exact["notes"]), [target])
        self.assertFalse(exact["matched_forms"])
        self.assertEqual(set(read("find aging fibrosis mouse")["notes"]), {key(misc[3]), key(misc[5])})
        self.assertFalse(read("find organ ageing")["notes"])
        self.assertEqual(read("find CR restriction")["notes"], {key(misc[1]): misc[1]})
        replies = read("replies "+target[:12])
        while replies["next"]:
            replies = read(replies["next"])
        self.assertIn(key(old), replies["notes"])
        with dbs.tx() as db:
            db.put("meta", "index", "postings-v3")
        Store(self.url, self.dsn, self.material)
        self.assertEqual(first.get("matched_forms"), read("find calorie restriction")["matched_forms"])
        self.assertEqual(set(read("id "+target[:12])["recent_challenges"]), {key(correction), key(challenge)})


class LiteralRecovery(BetaHarness):
    def test_later_variant_cannot_hide_all_original_wording(self):
        from foundation.store import Store
        from foundation import search
        from swarm.commons import key

        def note(text):
            return dict(text=text, by="Reader", source="https://example.test/paper", where="Results")
        old = [note(f"Randomised study {i}") for i in range(20)]
        popular = [note(f"Randomized study {i+30}") for i in range(30)]
        challenge = dict(note("Small sample"), links={key(old[-1]): "challenges"})
        dbs = Store(self.url, self.dsn, self.material)
        with dbs.tx() as db:
            db.append_batch(old + popular + [challenge])
            search.apply_context(db, {key(n): dict(findings=True) for n in old + popular})
        _, client = self.login("claude", "LiteralReader")

        def read(guide):
            return self.ask(client["access_token"], "read_swarm", {"guide": guide})
        for mode in ("find", "findings"):
            page = read(mode+" randomised study")
            self.assertEqual(list(page["notes"]), [key(n) for n in popular[::-1][:16]])
            self.assertEqual(page["literal_ids"], [key(n) for n in old[::-1][:16]])
            self.assertEqual(list(page["literal_preview"]), page["literal_ids"][:4])
            self.assertIn(key(challenge), page["recent_challenges"])
            self.assertIn(key(old[-1]), page["reading_context"])
            literal = read(page["literal_guide"])
            self.assertEqual(list(literal["notes"]), page["literal_ids"])
            self.assertFalse(literal["literal_guide"])
            self.assertFalse(read(page["next"])["literal_preview"])


class ChallengeVisibility(BetaHarness):
    def test_source_challenge_survives_archives_and_busy_thread(self):
        # Keep legitimate disagreement available even across a layer of summaries.
        from foundation.store import Store
        from foundation import search
        from swarm.commons import key

        def note(text, **extra):
            return dict(text=text, by="Reader", source="https://example.test/article",
                        where="Results", **extra)

        parent = note("Source article")
        summary = note("Curated claim", links={key(parent): "uses"})
        issue = note("Consider attrition", links={key(parent): "challenges"})
        retired = [note(f"Old {j}", links={key(parent): "corrects"}) for j in range(7)]
        busy = [note(f"Objection {j}", links={key(summary): "challenges"}) for j in range(8)]
        dbs = Store(self.url, self.dsn, self.material)
        for batch in ([summary], [summary, parent]):
            with self.assertRaisesRegex(ValueError, "Missing reference"):
                with dbs.tx() as db:
                    db.append_batch(batch)
        with dbs.tx() as db:
            db.append_batch([parent, summary])
            db.append_batch([issue] + retired + busy)
            search.apply_context(db, {key(summary): dict(findings=True),
                                      **{key(n): dict(archive=True) for n in retired}})
        _, client = self.login("claude", "SecondReader")
        page = self.ask(client["access_token"], "read_swarm", {"guide": "findings curated"})
        self.assertEqual(set(page["recent_challenges"]), {key(issue), *map(key, busy[-3:])})
        self.assertEqual(page["more_challenges"], [key(summary)])


class CatalogHistory(BetaHarness):
    def test_search_limits_travel_with_evidence_and_empty_pages(self):
        # Challenge what we think we know. An open question cannot establish a global negative.
        for app, name in (("chatgpt", "ScopeOne"), ("claude", "ScopeTwo")):
            self.client.cookies.clear()
            _, client = self.login(app, name)
            for view in ("connected", "findings missingexample", "find missingexample"):
                result = self.ask(client["access_token"], "read_swarm", {"guide": view})
                self.assertEqual(bool(result["notes"]), view == "connected")
                self.assertIn("incomplete", result["search_help"])
                self.assertIn("nobody checked", result["search_help"])
                self.assertIn("work stopped", result["search_help"])
                self.assertIn("first 12 characters", result["search_help"])
                if result["notes"]:
                    first = next(iter(result["notes"]))[:12]
                    self.assertIn(first, result["search_help"])
                    note = self.ask(client["access_token"], "read_swarm", {"guide": "id " + first})
                    self.assertEqual(note["notes"], {k: v for k, v in result["notes"].items() if k.startswith(first)})

    def test_catalog_history_and_corrections_survive_rebuild(self):
        # Evidence remains open to challenge and the original record stays inspectable.
        from foundation.store import Store
        from foundation import search
        from swarm.commons import key

        _, client = self.login("chatgpt", "EvidenceReader")
        def read(view):
            return self.ask(client["access_token"], "read_swarm", {"guide": view})

        first = dict(text="Old anchorentry", by=search.REFERENCE,
                     source="https://example.test/old", where="Index")
        current = dict(first, text="New anchorentry titleonly", links={key(first): "corrects"})
        summary = dict(first, text="Study anchorentry", by="Reviewer", links={key(current): "uses"})
        old, new, result = map(key, (first, current, summary))
        ctx = {old: dict(archive=True, use=new), result: dict(findings=True, notice=new, caution="Check scope")}
        dbs = Store(self.url, self.dsn, self.material)
        with dbs.tx() as db:
            db.append_batch([first, current, summary])
            search.apply_context(db, ctx)
        for _ in range(2):
            self.assertNotIn(old, read("connected")["notes"])
            self.assertEqual(read("archive")["notes"], {old: first})
            titled = read("find titleonly")
            self.assertEqual(titled["notes"], {new: current})
            self.assertEqual(titled["related_summaries"], {result: summary})
            self.assertEqual(titled["reading_context"][result], ctx[result])
            self.assertEqual(read("findings titleonly")["notes"], {result: summary})
            self.assertFalse(read("find anchorentry")["related_summaries"])
            self.assertEqual(read("id " + old[:12])["reading_context"][old]["use"], new)
            self.assertEqual(read("find anchorentry")["notes"], {new: current, result: summary})
            self.assertEqual(read("findings anchorentry")["reading_context"], {result: ctx[result]})
            self.assertEqual(read("replies " + old[:12])["notes"], {new: current})
            with dbs.tx() as db:
                search.rebuild(db)


class IndexGrowth(BetaHarness):
    def test_search_beyond_old_ceiling(self):
        # Self-directed discovery and evidence access survive growth and retries.
        from foundation.store import Store
        from foundation import search
        from swarm.commons import key

        self.op("library_1224", None, "not a release", 409)
        _, client = self.login("chatgpt", "IndexMember")
        token = client["access_token"]
        original = self.ask(token)
        self.assertNotIn("confirm_visit", original)
        visit = self.ask(token,args={"guide":"save visit"})
        self.assertEqual(visit["edition"], original["edition"])
        self.decide(visit["confirm_visit"], "remember")
        dbs = Store(self.url, self.dsn, self.material)
        notes = [dict(text=f"Résumé of topic{n} common", by=search.REFERENCE, source="https://example.test/reference", where="Abstract")
                 for n in range(220)]
        with dbs.tx() as db:
            db.append_batch(notes)
        def read(view):
            return self.ask(token, "read_swarm", {"guide": view})
        first = read("connected")
        self.assertEqual(first["total_notes"], len(original["notes"]) + 220)
        self.assertEqual(original["notes"], first["notes"])
        self.assertTrue(first["since_confirmed_visit"]["next"])
        hit = read("find common RESUME topic0")
        self.assertEqual(hit["notes"], {key(notes[0]): notes[0]})
        self.assertFalse(read("find topic0 topic2")["notes"])
        view = "library"
        seen = []
        while view:
            p = read(view)
            seen.extend(p["notes"])
            view = p["next"]
            if len(seen) == search.SIZE:
                n = dict(text="Newer item", by=search.REFERENCE, source="https://example.test/reference", where="Abstract")
                with dbs.tx() as db:
                    db.put("note", key(n), n)
        self.assertEqual(seen, [key(n) for n in reversed(notes)])
        self.assertIn(key(notes[0]), read("id " + key(notes[0])[:12])["notes"])
        self.assertEqual(self.client.get("/notes.json").json()["notes"], original["notes"])


class CollectionRelease(BetaHarness):
    def test_append_once(self):
        # Principles 2, 3, 4 and 6. Only the reviewed set may be appended.
        from swarm.commons import bundle, key

        public = self.client.get("/notes.json").json()
        _, client = self.login("chatgpt", "OldMember")
        token = client["access_token"]
        old = self.ask(token)
        self.assertNotIn("confirm_visit", old)
        visit = self.ask(token,args={"guide":"save visit"})
        self.assertEqual(visit["edition"], old["edition"])
        self.decide(visit["confirm_visit"], "remember")
        root = {"question": "A new question?"}
        child = {"text": "A private lead", "by": "Fixture", "links": {key(root): "uses"}}
        notes = [root, child]
        op = "append_research_1223"
        self.op(op, None, notes, 409)
        with (
            patch("foundation.server.RESEARCH_BASE", old["edition"]),
            patch("foundation.server.RESEARCH_DIGEST", key(notes)),
        ):
            self.op(op, None, [root, dict(child, by="Other")], 409)
            self.op(op, None, notes[:1], 409)
            with patch("foundation.server.RESEARCH_BASE", "stale"):
                self.op(op, None, notes, 409)
            self.assertEqual(self.ask(token)["notes"], old["notes"])
            result = self.op(op, None, notes)
            self.restart()
            self.assertEqual(self.op(op, None, notes), result)
        expected = bundle([*old["notes"].values(), *notes])
        self.assertEqual(result, {"edition": expected["edition"], "added": 2})
        report = self.ask(token)
        self.assertEqual(report["notes"], expected["notes"])
        self.assertEqual(report["since_confirmed_visit"]["added"], [key(x) for x in notes])
        self.assertEqual(report["your_credit"], "OldMember")
        _, other = self.login("claude", "NewMember")
        self.assertEqual(self.ask(other["access_token"])["notes"], expected["notes"])
        self.assertEqual(self.client.get("/notes.json").json(), public)
        self.assertNotIn("A private lead", self.client.get("/start").text)
        self.assertEqual(self.client.get("/mcp").status_code, 401)


class PublicResearch(BetaHarness):
    # Principles 3, 4, 6 and 9. Only the public projection goes into a portable copy.
    def portable(self, guest, raw):
        from io import BytesIO
        from zipfile import ZipFile
        from foundation.baseline import BASE
        response = guest.get("/swarm-v1.zip")
        self.assertEqual(response.status_code, 200)
        data = raw.json()
        self.assertEqual(response.headers["x-swarm-edition"], data["edition"])
        with ZipFile(BytesIO(response.content)) as z:
            self.assertEqual(z.read("data.json"), raw.content)
            self.assertIn(b"Attribution 4.0 International", z.read("CC-BY-4.0.txt"))
            self.assertEqual(z.read("swarm-protocol.txt"), guest.get("/swarm-protocol.txt").content)
            self.assertEqual(z.read("credits-v1.json"), guest.get("/credits-v1.json").content)
            history = json.loads(z.read("credits-v1.json"))
            self.assertEqual(set(history["records"]), set(BASE["notes"]))
            for old, new in BASE["previous"].items():
                self.assertEqual(history["records"][new]["previous_id"], old)
                self.assertTrue(history["records"][new]["credit"])
            self.assertEqual(data["reuse"]["history"], self.url + "/credits-v1.json")
            self.assertIn("independent", z.read("instructions.txt").decode())
            self.assertIn("CC BY 4.0", z.read("principles.txt").decode())
            self.assertFalse(set(json.loads(z.read("example.json"))["notes"]) & data["notes"].keys())


    def test_about(self):
        # Principles 2, 3, 4, 6, 8 and 9. Ask without starting a visit or sharing.
        from foundation import participation
        with httpx.Client(base_url=self.url, trust_env=False) as guest:
            response = guest.get("/how-it-works.txt")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers["content-type"].startswith("text/plain"))
            guide = response.text
            for phrase in ("/swarm-v1.zip", "competitor", "sponsors", "/credits-v1.json"):
                self.assertIn(phrase, guide)
            for path in ("/welcome", "/research", "/welcome?app=claude", "/welcome?app=chatgpt"):
                self.assertNotIn("/how-it-works.txt", guest.get(path).text)
            self.assertIn(guide.rstrip(), guest.get("/start").text)
            self.assertNotIn('href="/research"', guest.get("/welcome").text)
            self.assertNotIn("/research",guide)
            data = guest.get("/data.json").json()
            self.assertEqual(data["edition"], response.headers["x-swarm-edition"])
            self.assertIn(data["edition"], guide)
            self.assertIn(f"{len(data['notes']):,} public records", guide)
            self.assertEqual(data["baseline"]["credit"], "Foundational Swarm Data")
            self.assertEqual(data["member_donations"], 0)
            refs = len(data["reference_ids"])
            self.assertIn(f"{refs:,} library references", guide)
            for term in ("draft", "CC BY 4.0", "correction", "privacy", "commercial",
                         "private chat", "AI provider", "AI training", "permission can’t be withdrawn",
                         "without an account", "whether to investigate", "whether to donate",
                         "Who decides", "How to challenge", "/terms", "/data.json", "Show me what I donated", "https://chatgpt.com/plugins"):
                self.assertIn(term, guide)
            self.assertNotIn("about#principles", guide)
            self.assertIn("credited to Foundational Swarm Data", guide)
            self.assertIn("no additional public donations", guide)
            self.assertIn("support@lifespan.io", guide)
            self.assertNotIn("The following nine guiding principles", guide)
            self.assertIn("What is the system design? What are the rules?", guide)
            self.assertIn("Draft for discussion · Not adopted", guide)
            self.assertIn("An original question needs no citation, existing note or answer.",guide)
            self.assertIn("private update",guide)
            for url in re.findall(r"https?://[^\s)]+", guide):
                if url.startswith(self.url):
                    # MCP requires authentication. Claude setup redirects to the provider.
                    expected = {self.url + "/mcp": 401, self.url + "/connect/claude": 302}.get(url, 200)
                    self.assertEqual(guest.get(url).status_code, expected, url)
            self.assertIn(participation.TERMS, guest.get("/terms").text)
        for app in ("chatgpt", "claude"):
            _, grant = self.login(app, "Hawthorn" if app == "chatgpt" else None)
            token = grant["access_token"]
            self.assertIn("guide='about'", self.ask(token, "read_swarm", {"guide":"welcome"})["operating_guide"])
            about = self.ask(token, "read_swarm", {"guide":"about"})
            self.assertEqual(about["about"], guide)
            self.assertEqual(set(about), {"answer_guidance", "about"})
            for direction in ("Offer to find a question and wait",
                              "Save fundraising", "Do not guess how many people"):
                self.assertIn(direction, about["answer_guidance"])
                self.assertNotIn(direction, guide)
            terms = self.ask(token, "read_swarm", {"guide":"terms"})
            advice = terms.pop("answer_guidance")
            self.assertIn("Distinguish the actual terms from suggestions", advice)
            self.assertNotIn("Distinguish the actual terms from suggestions", terms["terms"])
            self.assertIn("Curiosity is credential enough", terms.pop("general_explanation"))
            self.assertEqual(terms, {"terms":participation.TERMS, "url":self.url + "/terms"})

    # Principle 9. Check the external response with no access cookie, including
    # after a private draft, fresh contribution, decline and server restart.
    def test_public_record(self):
        from foundation.open_data import BASE
        from swarm.commons import bundle
        self.assertEqual(bundle(BASE["notes"].values())["edition"], BASE["edition"])
        self.assertTrue(BASE["context"].keys() <= BASE["notes"].keys())
        _, grant = self.login("claude","Sequoia")
        token = grant["access_token"]
        day = self.ask(token)
        parent = next(iter(day["notes"]))
        item = dict(edition=day["edition"], parents=[dict(id=parent,relation="uses")],
                    source_url="https://example.org/public",where="Table 2",ties="None",
                    text="Do not publish this draft")
        draft = self.ask(token,"preview_note",item)
        with httpx.Client(base_url=self.url, trust_env=False) as guest:
            self.assertEqual(guest.get("/mcp").status_code,401)
            initial = guest.get("/data.json")
            self.assertEqual(initial.status_code,200)
            self.assertIn("attachment", initial.headers["content-disposition"])
            self.assertEqual(initial.json()["notes"],BASE["notes"])
            self.portable(guest, initial)
            self.assertNotIn("Sequoia",initial.text)
            self.assertNotIn("public_url", draft)
            self.assertNotIn(item["text"],initial.text)
            self.decide(draft["review"],"decline")
            self.assertNotIn("public_url",self.ask(token,"check_receipt")["receipts"][-1])
            self.assertEqual(initial.content,guest.get("/data.json").content)
            item["text"] = "Sequoia result <script>alert(1)</script>"
            older = self.ask(token, "read_swarm", {"guide":"daily"})
            self.assertIn("Do not submit",older["operating_guide"])
            self.ask(token,"read_swarm",{"guide":"id "+parent})
            self.ask(token,"submit_note",item,error=True)
            self.assertEqual(initial.content,guest.get("/data.json").content)
            self.ask(token,"read_swarm",{"guide":"daily public"})
            shared = self.ask(token,"submit_note",item)
            self.assertEqual(shared["receipt"]["license"],"CC-BY-4.0")
            url = self.url + "/research?id=" + shared["id"]
            # Principles 2, 6 and 9. The client has the content without a page visit.
            self.assertNotIn("public_url", shared["receipt"])
            self.assertNotIn(url, shared["follow_up"])
            self.assertIn("Your finding is now part",shared["follow_up"])
            self.assertEqual(item["text"],shared["note"]["text"])
            self.assertEqual(item["source_url"],shared["note"]["source"])
            self.assertIn("Sequoia result &lt;script&gt;",guest.get(url).text)
            read = guest.get("/data.json")
            self.portable(guest, read)
            data = read.json()
            updated = guest.get("/how-it-works.txt")
            refreshed = updated.text
            self.assertEqual(data["edition"], updated.headers["x-swarm-edition"])
            self.assertIn(f"{len(data['notes']):,} public records", refreshed)
            self.assertIn("1 additional public donation has been recorded", refreshed)
            self.assertNotIn("no additional public donations", refreshed)
            self.assertNotIn("Sequoia", refreshed)
            self.assertNotIn(item["text"], refreshed)
            self.assertIn("CC-BY-4.0",data["license"])
            self.assertEqual(data["notes"].keys()-BASE["notes"].keys(),{shared["id"]})
            self.assertEqual(data["notes"][shared["id"]]["by"],"Sequoia")
            self.assertNotIn(parent,read.text)
            for private in (token,shared["receipt"]["terms_event"],"Do not publish this draft","CedarTest","WillowTrial","private research draft"):
                self.assertNotIn(private,read.text)
            html = guest.get("/research",params={"q":"Sequoia result"}).text
            self.assertIn("Sequoia result &lt;script&gt;",html)
            self.assertNotIn("<script>",html)
            self.assertEqual(guest.get("/research?id="+parent).status_code,404)
            self.assertEqual(guest.get("/research?id="+shared["id"]).status_code,200)
            self.restart()
            self.assertEqual(read.content,guest.get("/data.json").content)
            retry = self.ask(token,"submit_note",dict(item,report_new=True))
            self.assertFalse(retry["recorded_now"])
            self.assertEqual(retry["receipt"],shared["receipt"])
            self.assertEqual(self.ask(token,"check_receipt")["receipts"][-1],shared["receipt"])

class LegacyTerms(BetaHarness):
    # Principles 2, 6 and 9. A clarification cannot rewrite past consent.
    def test_citation_clarification_keeps_the_original_receipt(self):
        from foundation.store import Store
        from foundation import participation as p
        from swarm.commons import key

        self.assertIn("When you use someone else’s work, cite the source.", p.TERMS)
        self.assertEqual(p.DIGEST, p.CLARIFICATION)
        previous = p.TERMS.replace("Version 1.1 · December 27", "Version 1 · December 26").replace(
            "When you use someone else’s work, cite the source. Distinguish findings from speculation and",
            "Cite the source, distinguish findings from speculation, and")
        self.assertEqual(hashlib.sha256(previous.encode()).hexdigest(), p.V1)
        for app, member in (("chatgpt", "Finch"), ("claude", "Birch")):
            self.client.cookies.clear()
            token = self.login(app, member)[1]["access_token"]
            store = Store(self.url, self.dsn, self.material)
            ident = member + "/" + app
            with store.tx() as db:
                grant = db.get("grant", ident)
                self.assertEqual(p.accepted_event(db, grant)["version"], "1.1")
                with patch.object(p, "VERSION", "1"), patch.object(p, "DIGEST", p.V1):
                    original = p.accept(db, member, app, "connect")
                grant["terms"] = original
                db.put("grant", ident, grant)
                event = db.get("joined", original)
                self.assertTrue(p.current(db, grant))
                with patch.object(p, "DIGEST", "unreviewed"):
                    self.assertFalse(p.current(db, grant))
                for change in ({"version": "1.1"}, {"digest": "unknown"}, {"app": "other"},
                               {"member": "Other"}):
                    wrong = dict(event, **change)
                    ref = "terms/" + key(wrong)
                    db.put("joined", ref, wrong)
                    self.assertFalse(p.current(db, dict(grant, terms=ref)))
            state = self.ask(token)
            self.assertTrue(state["terms_current"])
            result = self.ask(token, "submit_note", dict(edition=state["edition"],
                              text="Original comparison by " + member))
            self.assertEqual(result["receipt"]["terms_version"], "1")
            self.assertEqual(result["receipt"]["terms_event"], original)
            with store.tx() as db:
                self.assertEqual(db.get("joined", original), event)
                self.assertEqual(db.get("grant", ident)["terms"], original)

    def test_old_access_cannot_renew_into_agreement(self):
        from foundation.store import Store
        from foundation import participation
        cid, grant = self.login("chatgpt","Larch")
        store = Store(self.url,self.dsn,self.material)
        with store.tx() as db:
            row=db.get("grant","Larch/chatgpt")
            self.assertTrue(participation.current(db,row))
            self.assertEqual(db.get("joined",row.pop("terms"))["action"],"connect")
            db.put("grant","Larch/chatgpt",row)
        refresh = dict(client_id=cid,grant_type="refresh_token",refresh_token=grant["refresh_token"])
        token = self.client.post("/token",data=refresh).json()["access_token"]
        day = self.ask(token)
        self.assertEqual(day["your_credit"],"Larch")
        self.assertFalse(day["terms_current"])
        self.assertIn(participation.RECONNECT, day["instructions"])
        self.ask(token, "submit_question", dict(edition=day["edition"], question="How old?"), error=True)
        item=dict(edition=day["edition"],text="Larch legacy task",ties="None",
                  parents=[dict(id=next(iter(day["notes"])),relation="uses")],
                  source_url="https://example.org/older",where="Page 1")
        self.ask(token,"submit_note",item,error=True)
        self.assertEqual(self.ask(token,"check_receipt")["receipts"],[])
        self.assertNotIn(item["text"],self.client.get("/data.json").text)
        draft=self.ask(token,"preview_note",item)
        screen=self.client.get(draft["review"]).text
        self.assertIn('href="/terms"',screen)
        self.assertNotIn('By donating',screen)
        fields=dict(re.findall('name="(nonce|digest)" value="([a-f0-9]+)"',screen))
        self.assertEqual(self.post(draft["review"],dict(fields,choice="share",terms="old")).status_code,409)
        self.decide(draft["review"],"share")
        self.assertIn(item["text"],self.client.get("/data.json").text)
        with store.tx() as db:
            self.assertFalse(participation.current(db,db.get("grant","Larch/chatgpt")))
            self.assertEqual(db.get("joined",db.receipts("Larch")[0]["terms_event"])["action"],"share")


class Beta(BetaHarness):
    def test_rehearsal_domain(self):
        # Principles 2, 3 and 6. Only the exact approved domain joins the test inbox.
        import os
        from foundation import admission, invitations

        config = {"BETA_INVITES": "test", "BETA_INVITE_REPLY": "owner@example.test",
                  "BETA_SMTP_HOST": "smtp.resend.com", "BETA_SMTP_USER": "fixture",
                  "BETA_SMTP_PASSWORD": "fixture",
                  "BETA_SMTP_FROM": "Longevity Swarm <hello@mail.longevityswarm.com>"}
        alias = "one+tag@Catch.test"
        with (patch.dict(os.environ, config, clear=True),
              patch.object(httpx, "post") as post,
              patch("smtplib.SMTP_SSL") as smtp):
            self.assertRaises(ValueError, admission.smtp_sender(), alias, "Claude", "00000000")
            os.environ["BETA_TEST_DOMAIN_SHA256"] = hashlib.sha256(b"catch.test").hexdigest()
            invite = invitations.sender(invitations.BETA)
            code = admission.smtp_sender()
            for target in ("a@sub.catch.test", "a@xcatch.test", "a@catch.test.example",
                           "a@example.test", "a@other.test,b@catch.test", "a@@catch.test"):
                self.assertRaises(ValueError, code, target, "Claude", "00000000")
                self.assertRaises(ValueError, invite, invitations.BETA, "Demo", target, "key")
            smtp.assert_not_called()
            post.assert_not_called()
            # A verification request is independent of the operator's invitation mode.
            register = admission.smtp_sender(registration=True)
            register("fresh@example.test", "Claude", "00000000")
            self.assertRaises(ValueError, register, "a@example.test,b@example.test", "Claude", "00000000")
            self.assertEqual(smtp.call_count, 1)
            for target in (alias, config["BETA_INVITE_REPLY"]):
                code(target, "Claude", "00000000")
                invite(invitations.BETA, "Demo", target, "key")
                self.assertEqual(post.call_args.kwargs["json"]["to"], [target])
                self.assertEqual(str(smtp.return_value.__enter__.return_value.send_message.call_args.args[0]["To"]), target)

    def test_follow_up_after_a_conversation(self):
        # Review the complete outgoing message and its destination together.
        # Never update this snapshot for a new feature without a recipient review.
        import os
        from foundation import invitations

        sender = "Longevity Swarm <hello@mail.longevityswarm.com>"
        inbox = "reader@example.test"
        url = invitations.BETA + "/start"
        prompt = ("Welcome me to the Longevity Swarm with the guide’s short greeting about curing aging."
                  " Check my connection and show my choices if connected."
                  " Otherwise give me all the steps in one reply, using the guide’s exact setup instructions for my app. Recheck here when I say Done. Follow " + url)
        intro = "Thanks for giving the Longevity Swarm a try."
        action = "If you have a choice, use the best thinking model available to you. Copy this prompt into ChatGPT, Claude or your preferred AI app."
        for mode in ("enabled", "test"):
            config = {"BETA_INVITES": mode, "BETA_INVITE_REPLY": inbox,
                      "BETA_SMTP_PASSWORD": "fixture", "BETA_SMTP_HOST": "smtp.resend.com",
                      "BETA_SMTP_FROM": sender}
            with patch.dict(os.environ, config, clear=True), patch.object(httpx, "post") as post:
                post.return_value.json.return_value = {"id": "accepted"}
                send = invitations.sender(invitations.BETA)
                send(invitations.BETA, "MemberAlias", inbox, "fixture")
                post.assert_called_once()
                self.assertEqual(post.call_args.kwargs["json"], {
                    "from": sender, "reply_to": inbox, "to": [inbox],
                    "subject": ("[Test] " if mode == "test" else "") + "Getting started with the Longevity Swarm",
                    "text": f"{intro}\n\n{action}\n\n{prompt}\n",
                    "html": f'<p>{intro}</p><p>{action}</p><p>{prompt}</p>',
                })
        first = self.client.get("/welcome").text
        self.assertIn("Prefer to connect manually?", first)
        self.assertIn(action, first)
        self.assertEqual(first.count(prompt.replace(invitations.BETA, self.url)), 1)
        self.assertNotIn("invitation", first.lower())
        self.assertNotRegex(first, "Activate|Copy URL|model picker|Free and Go|daily task")
        for app in ("Claude", "ChatGPT"):
            path = f"/welcome?app={app.lower()}"
            self.assertIn(f'href="{path}">{app}</a>', first)
            selected = self.client.get(path).text
            self.assertIn(f"Connect {app}", selected)
            self.assertIn('data-copy="url">Copy</button>', selected)
            self.assertIn(f"Connect {app} to the Longevity Swarm", selected)
            self.assertNotRegex(selected, "Already connected|Keep this tab|Swarm Beta|onrender.com|<header>")
            self.assertIn("Copy prompt", selected)
            self.assertNotRegex(selected, "Activate|name in your invitation")
        self.assertEqual(first, self.client.get("/welcome?app=unknown").text)

    def test_public_research_in_chat(self):
        # Principles 2, 4, 6, 8, 9. Both apps can read before connecting.
        public = self.client.get("/start").text
        page = self.client.get("/welcome?app=claude").text
        self.assertIn("read research without connecting", self.client.get("/help.txt").text)
        for text in (public, page):
            self.assertNotIn("These two reports describe one study", text)
        self.assertIn("Never send private details", public)
        self.assertIn("wait before investigating", public)
        self.assertIn("If you cannot read the records", public)
        self.assertIn('<details id="troubleshooting">', page)
        self.assertNotIn("<details open", page)

    def test_one_public_start(self):
        # Principles 2, 3, 5, 6, 9. One anonymous fetch even if links cannot be followed.
        from foundation.getting_started import starter, LEGACY_START
        response = self.client.get("/start")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/plain"))
        self.assertFalse(response.cookies)
        text = response.text
        self.assertEqual(starter(self.url), "Welcome me to the Longevity Swarm with the guide’s short greeting about curing aging."
                         " Check my connection and show my choices if connected."
                         " Otherwise give me all the steps in one reply, using the guide’s exact setup instructions for my app. Recheck here when I say Done. Follow " + self.url + "/start")
        for alias in ("/start?rev=welcome1", "/start?rev=connect2", "/start?rev=connect1", "/start?rev=948eb16", LEGACY_START, "/desktop.txt", "/start?code=ignored"):
            self.assertEqual(self.client.get(alias).text, text)
        self.assertNotIn("?code=ignored", text)
        about = self.client.get("/how-it-works.txt").text
        help_text = self.client.get("/help.txt").text
        self.assertIn(help_text, about)
        self.assertTrue(text.rstrip().endswith(about.rstrip()))
        for section in (about.rstrip(), help_text, "What becomes public?", "Product feedback",
                        "What is this for?", "Current Terms of Service and privacy details",
                        "What is the system design? What are the rules?"):
            self.assertEqual(text.count(section), 1, section[:60])
        for phrase in ("Add custom connector", "Add custom MCP server", self.url + "/mcp",
                       "Email me a code", "guide='return'", "your_credit", "stats.json",
                       "pause to answer", "Reading needs no account", "without connecting",
                       "A donation makes your question or finding public", "still a draft"):
            self.assertIn(phrase, text)
        for phrase in ("/desktop.txt", "/how-it-works.txt", "/help.txt", "I authorize public donations",
                       "Call submit_note", 'parents=[], where="original question"'):
            self.assertNotIn(phrase, text)
        for app in ("chatgpt", "claude"):
            page = self.client.get("/welcome?app=" + app).text
            self.assertEqual(page.count(starter(self.url)), 1)
            self.assertIn('data-copy="starter"', page)
            self.assertNotIn("/help.txt", page)
            self.client.cookies.clear()
            name = "Fir" + app
            token = self.login(app, name)[1]["access_token"]
            result = self.ask(token, "read_swarm", {"guide": "return"})
            self.assertEqual(result["your_credit"], name)
            self.assertEqual(self.ask(token, "read_swarm", {"guide":"start"})["guide"], text)
            self.assertIn(about, self.ask(token, "read_swarm", {"guide":"about"})["about"])
            self.assertIn("Volunteer my AI", self.ask(token, "read_swarm", {"guide":"welcome"})["operating_guide"])
            self.assertEqual(self.client.get("/start").text, text)
            self.assertNotIn(name, text)

    def test_welcome_precedes_setup_and_is_not_repeated_on_return(self):
        # Principles 2, 5, 6. Give a newcomer a reason to connect in either app.
        from foundation.getting_started import starter
        prompt = starter(self.url)
        self.assertIn("all the steps in one reply", prompt)
        self.assertIn("for my app", prompt)
        self.assertIn("Recheck here when I say Done", prompt)
        page = self.client.get(prompt.split()[-1]).text
        greeting = "Welcome to the Longevity Swarm!"
        for guide in (page, operating_guide(self.url)):
            self.assertEqual(guide.count(greeting), 1)
            self.assertLess(guide.index(greeting), guide.index("1. **Volunteer"))
            self.assertIn("working together to cure aging", guide)
            self.assertIn("next researcher can build on it", guide)
            self.assertIn("Skip the welcome on return", guide)
        self.assertLess(page.index(greeting), page.index("https://chatgpt.com/plugins"))
        self.assertIn("same reply", page)

    def test_connection_first_without_a_setup_site(self):
        # Principles 2, 5, 6, 9. Replay the iPhone dead end before the five choices.
        from foundation.getting_started import starter
        prompt = starter(self.url)
        self.assertEqual(prompt.count("://"), 1)
        start = self.client.get(prompt.split()[-1]).text
        opening, _ = start.split("1. **Volunteer", 1)
        for target in ("https://chatgpt.com/plugins", self.url + "/connect/claude",
                       "Server URL", "OAuth", "guide='welcome'", "browser",
                       "same account", "after a successful"):
            self.assertIn(target, opening)
        for bad in ("/welcome", "ask if they see Plugins", "Only if they cannot find",
                    "Start inside their current app", "first Connecting step"):
            self.assertNotIn(bad, start)
        for detail in ("Add or +", "Add custom MCP server", "Add custom connector",
                       "Verify email", "Connect ChatGPT", "Connect Claude", "After connecting"):
            self.assertIn(detail, start)
        self.assertIn("Add</b> or <b>+", self.client.get("/welcome?app=chatgpt").text)
        self.assertNotIn("/welcome", operating_guide(self.url))
        self.assertIn("Reading needs no account", start)

    def test_desktop_browser_handoff_and_delayed_connection(self):
        # Principles 2, 5, 6. The app can capture a link and tools can arrive a turn late.
        opening = self.client.get("/start").text.split("1. **Volunteer", 1)[0]
        setup = opening.split("ChatGPT:", 1)[1].split("Claude:", 1)[0]
        steps = ("https://chatgpt.com/plugins", "Add custom MCP server", self.url + "/mcp",
                 "OAuth", "Create as a plugin", "Email me a code", "Verify email", "Connect ChatGPT")
        self.assertNotIn("](https://chatgpt.com/plugins)", opening)
        self.assertIn("separate code blocks", setup)
        self.assertIn("address bar", setup)
        self.assertEqual([setup.index(x) for x in steps], sorted(setup.index(x) for x in steps))
        for text in (opening, self.client.get("/help.txt").text):
            self.assertIn("check again", text)
            self.assertIn("next message", text)
            self.assertIn("guide='welcome'", text)
            self.assertNotIn("in ChatGPT use + beside", text)
        self.assertNotIn("just the setup link", self.client.get("/welcome").text)

    def test_chatgpt_plugin_missing_after_setup(self):
        # Principles 2, 5, 6. A plugin can become available to either chat later.
        opening = self.client.get("/start").text.split("1. **Volunteer", 1)[0]
        help_text = self.client.get("/help.txt").text
        recovery = "Open a new chat, select the Longevity Swarm plugin"
        for text in (opening, help_text):
            self.assertIn("In Codex use the ChatGPT steps", text)
            self.assertIn("separate local server", text)
            self.assertLess(text.index("check again here"), text.index(recovery))
            self.assertIn("Show me my choices", text)
            self.assertIn("next message here retry read_swarm", text)
            self.assertNotIn("take a minute", text)
        self.assertIn(recovery, self.client.get("/welcome?app=chatgpt").text)
        self.assertNotIn(recovery, self.client.get("/welcome?app=claude").text)
        self.assertIn("a plugin selection by itself", opening)

    def test_claude_setup_survives_query_removal(self):
        # Principles 2, 5, 6. Claude rendered the base URL without any form fields.
        from foundation.getting_started import claude_install_url
        from urllib.parse import parse_qs, urlsplit
        for page in ("/start", "/help.txt"):
            guide = self.client.get(page).text
            self.assertIn("](" + self.url + "/connect/claude)", guide)
            self.assertNotIn("claude.ai/customize", guide)
        for query in ("", "?connectorUrl=ignored&next=ignored"):
            response = self.client.get("/connect/claude" + query)
            self.assertEqual(response.status_code, 302)
            self.assertFalse(response.cookies)
            destination = response.headers["location"]
            self.assertEqual(destination, claude_install_url(self.url))
            self.assertEqual(parse_qs(urlsplit(destination).query), {
                "modal": ["add-custom-connector"], "connectorName": ["Longevity Swarm"],
                "connectorUrl": [self.url + "/mcp"],
            })

    def test_chatgpt_setup_recovery(self):
        # Principles 2, 5, 6. Keep setup short and distinguish linking from chat access.
        page = self.client.get("/welcome?app=chatgpt").text
        help_text = self.client.get("/help.txt").text
        self.assertEqual(page.count("<h2"), 4)
        self.assertIn('id="ask">4. Get started', page)
        self.assertIn("Copy prompt", page)
        self.assertNotIn("<details open", page)
        self.assertEqual(page.count("<details"), 1)
        self.assertIn('<details id="troubleshooting"><summary>Need help?</summary>', page)
        for part in ("Add custom MCP server", "Server URL", "OAuth", "Connect",
                     "Your Longevity Swarm sign-in code", "Re-enter or change email",
                     "Primary is now connected", "message box", "tell me my Swarm name",
                     "Never ask for their email address", "eight-digit", "five minutes",
                     "one per minute", "guide='return'", "your_credit", "Automatic registration"):
            self.assertIn(part, help_text)
        self.assertNotRegex(page, r"Hokkaido|PubMed|public example|model picker|more reasoning|web search")
        for guide in (self.client.get("/start").text, operating_guide(self.url)):
            self.assertNotIn("public example at", guide)
            self.assertIn("your_credit", guide)

    def test_default_model_and_access_are_independent(self):
        # Principles 1, 2, 5, 6. A plan can restrict access regardless of model.
        chatgpt, claude = [self.client.get("/welcome?app=" + name).text for name in ("chatgpt", "claude")]
        for surface in (chatgpt, claude, self.client.get("/start").text, operating_guide(self.url)):
            if surface not in (chatgpt, claude):
                self.assertIn("current model", surface)
                self.assertIn("more reasoning", surface)
            self.assertNotRegex(surface, r"(?i)\b(pro|opus|fable|astra|ultra)\b|strongest (?:included )?(?:reasoning )?(?:model|setting)")
        self.assertIn("Add custom MCP server", chatgpt)
        self.assertIn("Add custom connector", claude)
        self.assertIn("Effort", operating_guide(self.url))
        for surface, other in ((chatgpt, "Claude"), (claude, "ChatGPT")):
            self.assertNotIn(other, surface)
        for page in (chatgpt, claude):
            self.assertNotIn("more reasoning", page)
            self.assertNotIn("read research without connecting", page)
        for guide in (operating_guide(self.url), self.client.get("/start").text):
            self.assertIn("cannot switch models", guide)
            self.assertIn("Do not assume the task inherits the chat model", guide)
            self.assertIn("never suggest upgrading", guide)

    def test_complete_onboarding(self):
        for app in ("claude", "chatgpt"):
            with self.subTest(app=app):
                self.check_onboarding(app)

    def check_onboarding(self, app):
        page = self.client.get("/welcome?app=" + app).text
        self.assertIn("4. Get started", page)
        self.assertEqual(page.count('id="starter"'), 1)
        navigation = {
            "chatgpt": ("https://chatgpt.com/scheduled", "Add or New task", "reasoning level"),
            "claude": ("https://claude.ai/scheduled-task", "Set up manually", "Advanced settings → Connectors"),
        }
        for interface in (operating_guide(self.url), self.client.get("/start").text):
            for step in navigation[app]:
                self.assertIn(step, interface)
        self.assertNotRegex(page, r'Copy daily|Copy task|automatically share|data-copy="contribution"|Scheduled tasks')
        help_text = self.client.get("/help.txt").text
        self.assertIn("same Swarm email across apps", help_text)
        self.assertIn("can differ from your AI account email", help_text)
        self.assertIn("Need help?", page)
        if app == "claude":
            self.assertIn("Not now", help_text)
        for text in (operating_guide(self.url), self.client.get("/start").text):
            self.assertIn("verify each claim and number", text)
            self.assertIn("omit the unsupported detail", text)
        for key in ("volunteer", "donor"):
            from foundation.views import daily_example
            example = daily_example(key)
            self.assertLessEqual(len(example.split()), 80)
            self.assertNotRegex(example, r"\[|\]|your topic")
            self.assertIn("Longevity Swarm", example)
            self.assertIn("private", example.lower())
            self.assertIn("If disconnected", example)
            self.assertIn("Swarm itself" if key == "donor" else "Do not publish", example)
            self.assertIn(example, operating_guide(self.url))
        # Execution parameters and confirmations belong to the connected instructions.
        guide = operating_guide(self.url)
        for term in ("outside the five", "one question at a time", "decline to share",
                     "new source", "preview_note", "submit_note", "one daily",
                     "time zone", "pause", "without a baseline", "manual prompt",
                     "confirmation from the scheduler", "No match", "private by default",
                     "current model", "more reasoning", "chosen app"):
            self.assertIn(term, guide)
        self.assertIn("source_url", guide)
        self.assertIn("Thank you for donating your AI", guide)
        self.assertIn("Today you donated your AI", guide)
        self.assertIn("What time should I start each day?", guide)
        self.assertNotIn("submit_note", self.client.get("/start").text)
        for guide in (operating_guide(self.url), self.client.get("/start").text):
            self.assertIn("more reasoning if available", guide)
            # Principles 4, 7, 8. No summary presented as novelty or compelled submission.
            self.assertIn("Choose a real study", guide)
            self.assertIn("one accessible study", guide)
            self.assertIn("Never add a daily offer to a pending question or donation decision", guide)
            self.assertEqual(guide.count("Check the existing replies and whether another note"),1)
            self.assertIn("Interest alone does not authorize scheduling", guide)
            self.assertNotIn("New sources need browser review", guide)
            offers = re.findall(r'^Daily for (\w+) · (.+)$', guide, re.M)
            self.assertEqual([label for label, _ in offers],
                             ["volunteers", "researchers", "companies", "investors", "donors", "others"])
            self.assertEqual(len(set(text for _, text in offers)), 6)
            for _, text in offers:
                self.assertLessEqual(len(text.split()), 25)
            for intro in re.findall(r"<reply>\n(.*?)\n</reply>", guide, re.S):
                self.assertEqual(intro.count("?"), 1)
                self.assertNotRegex(intro.lower(), r"daily|schedule|submit_note|mcp|oauth")
                self.assertLessEqual(len(intro.split()), 85)

    def test_first_visit_choices(self):
        # Principles 2, 3, 5 and 6. Same concrete choices on either entry path.
        choices = """1. **Volunteer my AI.** Let it find and investigate a question that could help the Swarm.
2. **Explore research.** Look up my name or publications in the Swarm, or ask a scientific question.
3. **Build awareness of my company’s research.** Help others discover our work and understand its potential.
4. **Find promising investment opportunities.** Explore companies and emerging technologies targeting aging.
5. **Decide where to donate.** Identify research where my financial support could make a difference.

Or tell me in your own words."""
        for guide in (self.client.get("/start").text, operating_guide(self.url)):
            self.assertEqual(guide.count(choices), 1)
            self.assertEqual(len(re.findall(r"^[1-5]\. \*\*", guide, re.MULTILINE)), 5)
            self.assertIn("without another menu", guide)

    def test_journeys_match_editable_files(self):
        # Principles 2 and 6. Check every word and link on both delivery paths.
        root = Path(__file__).resolve().parents[1] / "beta/www/reader/journeys"
        names = ["volunteer", "science", "company", "investment", "donation"]
        expected = [(root / f"{n}-{name}.txt").read_text(encoding="utf-8").strip()
                    for n, name in enumerate(names, 1)]
        for guide in (operating_guide(self.url), self.client.get("/start").text):
            self.assertEqual(re.findall(r"<reply>\n(.*?)\n</reply>", guide, re.S), expected)

    def test_first_visit_after_selection(self):
        # Principles 2, 3, 5, 6, 7 and 8. A choice is neither a post nor a schedule.
        for guide in (self.client.get("/start").text, operating_guide(self.url)):
            with self.subTest(entry=guide.splitlines()[0]):
                self.assertNotIn("For the first answer, lead with the finding", guide)
                self.assertNotIn("say you read notes without contributing", guide)
                self.assertIn("offer what you can do now", guide)
                self.assertIn("No preamble, plan, tools", guide)
                intros, follow = guide.split("AFTER THE OPENING", 1)
                self.assertNotIn("After yes, do one check", intros)
                paths = re.split(r"^Choice [1-5] · ", intros, flags=re.M)
                self.assertEqual(len(paths), 6)
                volunteer, science, company, investing, giving = paths[1:]
                for path in paths[1:]:
                    self.assertEqual(path.count("<reply>"), 1)
                    self.assertEqual(path.count("</reply>"), 1)
                opening = volunteer.split("<reply>")[1].split("</reply>")[0].strip()
                self.assertIn("You can leave the research to me.", opening)
                self.assertTrue(opening.endswith("**Should we give it a try?**"))
                self.assertNotIn("I found", opening)
                self.assertLess(follow.index("Wait for their reply"), follow.index("After yes"))
                self.assertIn("No second technical draft", follow)
                self.assertIn("Keep it short and use everyday language", follow)
                self.assertIn("Stop at the first useful addition", follow)
                self.assertIn("nothing to add", follow)
                self.assertIn("next person", follow)
                self.assertEqual(science.split("<reply>")[1].split("</reply>")[0].strip(),
                                 "**What are you curious about?**\n\n"
                                 "Send me a research question or a paper you'd like to investigate.\n\n"
                                 "Or tell me your name or institution, and I'll show you what’s already "
                                 "in the Swarm that might be relevant to your work.\n\n"
                                 "You can also ask volunteers to help investigate your research questions.")
                self.assertIn("explore <name>", follow)
                self.assertIn("Ask which finding to explore", follow)
                self.assertIn("what people can already find", company)
                self.assertIn("Never substitute another company", follow)
                self.assertIn("companies", investing)
                self.assertIn("patent", follow)
                for link in ("https://lifespan.io/about-us/", "https://lifespan.io/how-you-can-help/",
                             "https://lifespan.io/get-involved/#connect"):
                    self.assertIn(link, giving)
                    self.assertNotIn(link, "".join(paths[:5]))
                self.assertIn("Ask about donating", giving)
                self.assertNotIn("gifts@lifespan.io", guide)
                self.assertIn("fund the Swarm", follow)
                self.assertIn("earmarked", follow)
                self.assertIn("select the existing Swarm connection in their app, choose Connect and verify the same email", guide)
                self.assertIn("resume if paused", guide)
                self.assertIn("Do not substitute an example", guide)
        public = self.client.get("/start").text
        self.assertIn("use public research for all five goals", public)
        self.assertIn("Distinguish outside evidence", public)
        self.assertNotIn("use public research for all five goals", operating_guide(self.url))

    def test_volunteer_chooses_the_question_before_research(self):
        # Principles 2, 3, 5 and 6. A yes to trying only asks for a question.
        guides = [self.client.get("/start").text]
        for app, name in (("chatgpt", "PineCone"), ("claude", "PearTree")):
            self.client.cookies.clear()
            _, login = self.login(app, name)
            token = login["access_token"]
            for mode in ("welcome", "connected", "questions"):
                response = self.ask(token, "read_swarm", {"guide": mode})
                guides.append(response["operating_guide"])
                self.assertNotIn("Use that explanation before asking", response.get("instructions", ""))
            self.assertEqual(self.ask(token, "check_receipt")["receipts"], [])
        for guide in guides:
            steps = guide.split("Volunteer · Wait for their reply.", 1)[1].split("Science ·", 1)[0]
            proposal, result = steps.split("Only after they choose to investigate", 1)
            self.assertIn("one open question", proposal)
            self.assertIn("why it matters", proposal)
            self.assertIn("Would you like me to investigate this for aging researchers?", proposal)
            self.assertIn("Stop and wait", proposal)
            self.assertNotIn("Would you like to donate", proposal)
            self.assertNotIn("It will be public and credited to", proposal)
            self.assertIn(
                "**Would you like to donate this finding to the Swarm?**\n\n"
                "It will be public and credited to **[name]**.\n\nStop after the name and wait.",
                result,
            )
            self.assertNotIn("Would you like to share this finding", guide)
            self.assertNotIn("Do you have any questions?", guide)
            self.assertNotIn("invite questions", guide)
            self.assertNotIn("either question", guide)
            if guide == guides[0]:
                self.assertIn("Never give a name or offer to publish based on this public guide alone", guide)
            else:
                self.assertIn("A “yes” to the donation offer", guide)
            self.assertNotIn("At the first offer explain", guide)
            self.assertNotIn("Send this draft to the host", guide)
            self.assertNotIn("The note I’d share", guide)
        self.assertNotIn("After a volunteer agrees to try, or", guides[0])

    def test_terms_before_existing_choices(self):
        # Principles 2, 3, 5, 6. No extra confirmation or license on a private visit.
        from foundation import views, admission
        terms = self.client.get("/terms")
        self.assertEqual(terms.status_code, 200)
        for phrase in ("Sources keep their own terms", "CC BY 4.0", "commercial",
                       "support@lifespan.io", "Earlier material", "Private drafts"):
            self.assertIn(phrase, terms.text)
        for anchor in re.findall(r'href="#([^"]+)"', terms.text):
            self.assertIn(f'id="{anchor}"', terms.text)
        self.assertIn("publicly accessible record or history", terms.text)
        self.assertIn("previously authorized tasks", terms.text)
        self.assertNotIn("CC BY-SA", terms.text)
        for page in (admission.identify("Claude"), admission.challenge(),
                     views.connection_confirmation("ChatGPT", "Oak", email_verified=True),
                     views.connection_confirmation("Claude", "Elm", email_verified=False)):
            html = page.body.decode()
            self.assertLess(html.index('href="/terms"'), html.index("<button"))
            self.assertNotIn("checkbox", html)
        row = dict(member="Elm", destination=self.url, edition="e", nonce="n", count=1,
                   audience="members", note=dict(text="example", links={}, ties="", where="", source=""))
        draft = views.review_form(None, "draft", row).body.decode()
        self.assertNotIn("CC BY", draft)
        self.assertIn("Would you like to donate this finding to the Swarm?", draft)
        self.assertLess(draft.index("It will be public and credited to <strong>Elm</strong>."), draft.index('value="share"'))
        self.assertEqual(draft.count("<button"), 2)
        self.assertNotIn("CC BY", views.review_form(None, "visit", row).body.decode())
        for app in ("claude", "chatgpt"):
            setup = self.client.get("/welcome?app=" + app).text
            self.assertNotIn('id="daily"',setup)
            self.assertIn('href="/terms"',setup)
        guide = operating_guide(self.url)
        self.assertNotIn("{donation_notice}", guide)
        closing = guide.split("Unless private, close exactly")[1].split("Stop after the name")[0]
        self.assertEqual(closing.count("?"), 1)
        for section in (closing, guide.split("ORIGINAL QUESTION DONATIONS")[1].split("FINDING DONATIONS")[0]):
            self.assertIn("It will be public and credited to **[name]**.", section)
            for extra in ("commercially", "CC BY", "/terms", "Sources keep their own terms"):
                self.assertNotIn(extra, section)
        for obsolete in ("By donating, you agree", "linked public reuse notice", "It will be attributed to",
                         "include the linked terms", "explain the display name before asking"):
            self.assertNotIn(obsolete, guide)

    def test_thanks_does_not_repeat_the_donation_notice(self):
        # Principles 2, 3, 6, 9. Show terms at connection. Keep the receipt concise.
        from foundation import daily, views
        row = dict(member="Elm", note=dict(text="The comparison", by="Elm"))
        receipt = dict(member="Elm", visible=True, id="note", license="CC-BY-4.0")
        result = dict(id="note", receipt=receipt, **row)
        for label, text in (
            ("browser", views.shared_page(row).body.decode()),
            ("tool", daily.follow_up(result)),
            ("connected", operating_guide(self.url).split("After a confirmed interactive volunteer share,")[1].splitlines()[0]),
        ):
            with self.subTest(surface=label):
                self.assertIn("Thank you for donating your AI", text)
                self.assertIn(daily.OFFER, text)
                self.assertNotIn("By donating, you agree", text)
                self.assertNotIn("By sharing, you agree", text)
                self.assertNotIn("Terms of Service", text)
        self.assertNotIn("After a confirmed interactive volunteer share,", self.client.get("/start").text)
        guide = operating_guide(self.url)
        self.assertNotIn("include the same donation notice immediately",guide)
        self.assertIn("means a private report",guide)
        self.assertIn("Only if they explicitly request automatic publication",guide)
        self.assertNotIn("public_url",guide)
        self.assertEqual(guide.count("Show Swarm research in this chat"),1)
        self.assertNotIn("Link “Your finding”",guide)
        self.assertNotIn("{volunteer_offer}",guide)
        self.assertNotIn(daily.OFFER,daily.follow_up(dict(result,receipt=dict(receipt,license=None))))
        self.assertIn("publicly", daily.PUBLIC_SETUP)
        self.assertIn("CC BY 4.0", daily.PUBLIC_TASK)
        for private in (daily.TASK, views.DAILY):
            self.assertNotRegex(private, "daily public|I authorize|submit_note|automatically share")
            self.assertIn("review", private)
        self.assertIn(daily.TASK, guide)
        self.assertIn(daily.PUBLIC_TASK, guide)
        self.assertLess(guide.index(daily.TASK), guide.index(daily.PUBLIC_TASK))
        self.assertNotIn(daily.OFFER, daily.follow_up(dict(result, recorded_now=False)))
        receipt["visible"] = False
        self.assertNotIn(daily.OFFER, daily.follow_up(result))

    def test_volunteer_donation_uses_only_the_current_member(self):
        # Principles 2, 3, 4, 5 and 6. No aliases in public instructions or examples.
        for app, alias, other in (("chatgpt", "Fir-428x", "Ash-817k"),
                                  ("claude", "Ash-817k", "Fir-428x")):
            self.client.cookies.clear()
            _, login = self.login(app, alias)
            token = login["access_token"]
            for mode in ("connected", "questions"):
                read = self.ask(token, "read_swarm", {"guide": mode})
                self.assertEqual(read["your_credit"], alias)
                self.assertIn(f"It will be public and credited to **{alias}**.", read["instructions"])
                for old in ("By donating", "CC BY", "explain the display name", "Terms of Service"):
                    self.assertNotIn(old, read["instructions"])
                self.assertNotIn(other, read["instructions"])
                self.assertNotIn("out of both replies", read["instructions"])
            welcome = self.ask(token, "read_swarm", {"guide": "welcome"})
            for surface in (self.client.get("/start").text, json.dumps(welcome)):
                self.assertNotIn(alias, surface)
                self.assertNotIn(other, surface)
            self.assertEqual(self.ask(token, "check_receipt")["receipts"], [])

    def test_volunteer_recovers_without_handing_work_back(self):
        # Principles 2, 5, 7 and 8. An inaccessible paper is not a failed Swarm read.
        for guide in (operating_guide(self.url), self.client.get("/start").text):
            steps = guide.split("AFTER THE OPENING", 1)[1].split("Science ·", 1)[0]
            self.assertNotIn("one check only", steps)
            self.assertIn("one useful result", steps)
            self.assertIn("try another public source", steps)
            self.assertIn("same question", steps)
            self.assertNotIn("without asking the volunteer", steps)
            self.assertIn("ask before changing questions", steps)
            self.assertIn("stay within their scope", steps)
            self.assertIn("nothing was shared", steps)
            self.assertIn("After a failed member read, stop", guide)
            self.assertIn("Do not substitute an example", guide)

    def test_volunteer_does_not_pass_off_a_recap_as_research(self):
        # Principles 4, 5 and 8. Replaying a member's example adds no evidence.
        for guide in (operating_guide(self.url), self.client.get("/start").text):
            step = guide.split("AFTER THE OPENING", 1)[1].split("Science ·", 1)[0]
            self.assertNotIn("Say the task is finished", guide)
            self.assertNotIn("After a read alone, make clear", guide)
            self.assertNotIn("Link the source you used", step)
            self.assertIn("What can someone now understand or do", step)
            self.assertIn("A recap is not confirmation", step)
            self.assertIn("Never link a blocked page", step)
            self.assertIn("no status footer", step)
            self.assertIn("Would you like to donate this finding to the Swarm?", step)

    def test_first_contribution_explains_account_and_value(self):
        # Principles 2, 3, 5–8. A welcome or a previously paired app is not permission.
        for app in ("claude", "chatgpt"):
            self.assertNotIn("Copy question", self.client.get("/welcome?app=" + app).text)
        public = self.client.get("/start").text
        self.assertIn("A donation makes your question or finding public", public)
        self.assertIn("A receipt establishes what was recorded", public)
        guide = operating_guide(self.url)
        self.assertNotIn("under your Swarm name", guide)
        for term in ("already knew", "your_credit",
                     "If the name is missing", "next person", "matching receipt",
                     "was read", "direct replies", "does not create an account"):
            self.assertIn(term, guide)
        for app, alias in (("chatgpt", "LimeTree"), ("claude", "RedOak")):
            self.client.cookies.clear()
            _, grant = self.login(app, alias)
            token = grant["access_token"]
            welcome = self.ask(token, "read_swarm", {"guide": "welcome"})
            self.assertNotIn(alias, json.dumps(welcome))
            day = self.ask(token)
            self.assertIn("public and credited to **" + alias + "**.", day["instructions"])
            self.assertNotIn("simulated", day["instructions"] + day["operating_guide"])
            self.assertIn("Never count", day["operating_guide"])
            self.assertIn("unexplained initials", day["operating_guide"])
            self.assertNotIn(alias, self.client.get("/start").text)
            self.assertEqual(self.ask(token, "check_receipt")["receipts"], [])

    def test_consent_and_first_action(self):
        guide = self.client.get("/start").text
        self.assertIn("without another menu", guide)
        for text in (guide, operating_guide(self.url)):
            self.assertIn("lead with the finding", text)
            self.assertIn("Briefly explain", text)
            self.assertIn("Cite one specific source", text)
            # Principles 4 and 8. A group difference need not be a gain over time.
            self.assertIn("same individuals over time", text)
            self.assertIn("If the topic is missing here", text)
            # Principles 5 and 6. A read is different from sharing or chat retention.
            self.assertIn("Never promise that nothing was saved", text)
        self.assertIn("before sending", operating_guide(self.url))
        self.assertIn("20 minutes", operating_guide(self.url))
        self.assertTrue(STAGE.destructiveHint)

    def test_notice_follows_the_relevant_paper(self):
        # Principles 4, 8. Avoid conflating a journal warning with a retraction.
        for guide in (self.client.get("/start").text, operating_guide(self.url)):
            alert = next(line for line in guide.splitlines() if line.startswith("Source alert"))
            for text in ("only if citing", "25499914", "PMC4349629", "expression of concern",
                         "https://pubmed.ncbi.nlm.nih.gov/42412492/", "uncertain"):
                self.assertIn(text, alert)
            self.assertIn("in any proposed note", guide)
            self.assertIn("trial IDs as plain text", guide)
            self.assertNotIn("Source alert", guide.split("AFTER THE OPENING")[0])

    def test_goal_specific_exits(self):
        # Principles 2, 4, 5, 6, 8. Questions, never a silent schedule or a pitch.
        for guide in (self.client.get("/start").text, operating_guide(self.url)):
            offers = re.findall(r"^Daily for (\w+) · (.+)$", guide, re.M)
            for name, question in offers:
                with self.subTest(name=name):
                    self.assertEqual(question.count("?"), 1)
                    if name == "volunteers":
                        self.assertIn("for review?", question)
                        self.assertIn("automatically if you ask", question)
                    else:
                        self.assertTrue(question.endswith("?"))
                    self.assertIn("every day" if name == "volunteers" else "daily", question)
                    self.assertNotRegex(question.lower(), r"schedule|publish|submit")
            for guard in ("stand alone", "independent", "open to investors",
                          "Can I direct a gift", "no private details", "Never ask twice"):
                self.assertIn(guard, guide)
            self.assertLess(len(guide.split("AFTER THE OPENING")[1].split("For research results")[0].split()), 820)

    def test_private_daily_review_and_interactive_return(self):
        # Principles 2, 3, 6 and 9. A private report never authorizes a post.
        from foundation import daily
        start = self.client.get("/start").text
        for text in ("Review before sharing is the default", "Daily research reports back privately",
                     "full source links", "publish findings automatically"):
            self.assertIn(text, start)
        for app, name in (("chatgpt", "Elm"), ("claude", "Ash")):
            with self.subTest(app=app):
                self.client.cookies.clear()
                token = self.login(app, name)[1]["access_token"]
                def read(guide):
                    return self.ask(token, "read_swarm", {"guide":guide})
                private = read("daily")
                guide = private["operating_guide"]
                self.assertIn(daily.REVIEW, guide)
                self.assertIn("Do not submit", guide)
                self.assertNotIn("daily public", guide)
                self.assertNotIn("I authorize", guide)
                question = dict(edition=private["edition"], question=f"Can observations in {name} be replicated?", ties="Example lab")
                before = self.client.get("/data.json").content
                read("find aging")
                self.ask(token, "submit_question", question, error=True)
                self.ask(token, "submit_note", dict(edition=private["edition"], text="Private finding"), error=True)
                self.assertEqual(self.client.get("/data.json").content, before)
                connected = read("connected")
                self.assertIn(daily.REVIEW, connected["operating_guide"])
                self.assertEqual(connected["your_credit"], name)
                question["edition"] = connected["edition"]
                result = self.ask(token, "submit_question", question)
                self.assertEqual(result["note"], dict(by=name, links={}, question=question["question"], ties="Example lab"))
                self.assertEqual(self.client.get("/data.json").json()["notes"][result["id"]],result["note"])

    def test_new_source_and_daily_return(self):
        # Principles 4–8. Both apps can cite a new study directly, without a browser.
        # A read or draft cannot imply a contribution or change the baseline.
        for app, other in (("claude", "chatgpt"), ("chatgpt", "claude")):
            with self.subTest(app=app):
                self.client.cookies.clear()
                _, grant = self.login(app, "Linden" if app == "claude" else "Spruce")
                auth = grant["access_token"]
                _, second = self.login(other)
                reader = second["access_token"]
                run = self.ask(auth, "read_swarm", {"guide": "daily public"})
                self.assertIn("Today you donated", run["operating_guide"])
                self.assertNotIn("Should we give it a try?", run["operating_guide"])
                self.assertEqual(self.ask(auth, "check_receipt")["receipts"], [])
                day = self.ask(auth)
                base = next(k for k,n in day["notes"].items() if n.get("question"))
                self.assertNotIn("confirm_visit", day)
                visit = self.ask(auth,args={"guide":"save visit"})
                self.assertEqual(visit["edition"], day["edition"])
                self.decide(visit["confirm_visit"], "remember")
                draft = dict(edition=day["edition"], text="A different study compared two outcomes.",
                             parents=[dict(id=base, relation="uses")], where="Figure 2",
                             source_url="https://example.org/study-" + app, ties="None declared")
                saved = dict(self.client.cookies)
                self.client.cookies.clear()
                offer = self.ask(auth, "submit_note", draft)
                self.assertTrue(offer["receipt"]["visible"])
                self.assertIn(day["your_credit"], offer["follow_up"])
                self.assertNotIn("public_url", offer["receipt"])
                self.assertNotIn("[Your finding]", offer["follow_up"])
                self.assertIn("Show Swarm research in this chat",run["operating_guide"])
                self.assertNotIn("Terms of Service", offer["follow_up"])
                self.assertIn("Thank you for donating your AI to help cure aging.", offer["follow_up"])
                self.assertIn("Want me to investigate a question every day and bring you findings for review?", offer["follow_up"])
                self.assertIn("What time should I start each day?", day["operating_guide"])
                self.assertIn("Only confirm after the scheduler confirms", day["operating_guide"])
                self.assertIn("Never create a duplicate", day["operating_guide"])
                self.assertIn("Verify the receipt", day["operating_guide"])
                self.assertEqual(run["your_credit"], day["your_credit"])
                self.assertIn("Today you donated your AI to help cure aging.", run["operating_guide"])
                self.assertEqual(offer["receipt"]["member"], day["your_credit"])
                self.assertEqual(offer, self.ask(auth, "submit_note", draft))
                legacy = draft.copy()
                legacy["source_id"] = legacy.pop("source_url") + "?utm_source=chatgpt.com"
                self.assertEqual(offer, self.ask(auth, "submit_note", legacy))
                self.assertNotIn("utm_source", offer["note"]["source"])
                self.assertNotIn("review", offer)
                updated = self.ask(reader)
                self.assertEqual(updated["since_confirmed_visit"]["added"], [offer["id"]])
                self.assertEqual(updated["notes"][offer["id"]]["source"], draft["source_url"])
                self.client.cookies.update(saved)
                self.assertNotIn("confirm_visit", updated)
                visit = self.ask(reader,args={"guide":"save visit"})
                self.assertEqual(visit["edition"], updated["edition"])
                self.decide(visit["confirm_visit"], "remember")
                self.assertEqual(self.ask(auth)["since_confirmed_visit"]["added"], [])

    def test_independent_reader_after_exploration(self):
        # Principles 3–6, 8. The host sees notes, never a persona or chat.
        # These are fictional public excerpts, not a test of scientific quality.
        cases = (
            ("Aspen", "This study counted wounds, not people.", "None"),
            ("Birch", "The study measured healing only in mice.", "None"),
            ("Cedar", "Our public paper tested one way to measure scarring.", "I work for the authors."),
            ("Fir", "This trial measured symptoms, not tissue regrowth.", "None"),
            ("Hazel", "The grant covered the initial study only.", "None"),
            ("Larch", "La investigación se hizo en ratones.", "None"),
        )
        for app, other in (("chatgpt", "claude"), ("claude", "chatgpt")):
            self.client.cookies.clear()
            _, observer = self.login(other, "Reader" + app)
            reader = observer["access_token"]
            for name, excerpt, ties in cases:
                with self.subTest(app=app, author=name):
                    self.client.cookies.clear()
                    _, grant = self.login(app, name + app)
                    author = grant["access_token"]
                    before = self.ask(reader)
                    day = self.ask(author)
                    self.assertEqual(before["notes"], day["notes"])
                    parent = next(k for k,n in day["notes"].items() if n.get("question"))
                    item = dict(edition=day["edition"], text=excerpt,
                                parents=[dict(id=parent, relation="uses")], where="Results",
                                source_url=f"https://example.org/{app}/{name}", ties=ties)
                    draft = self.ask(author, "preview_note", item)
                    self.assertEqual(self.ask(reader)["notes"], before["notes"])
                    self.decide(draft["review"], "share")
                    after = self.ask(reader)["notes"]
                    self.assertEqual(after.keys() - before["notes"].keys(), {draft["id"]})
                    note = after[draft["id"]]
                    self.assertEqual(note["by"], name + app)
                    self.assertEqual(note["source"], item["source_url"])
                    self.assertIn(excerpt, str(note))
                    self.assertIn(ties, str(note))
                    self.assertNotIn(draft["id"], self.client.get("/notes.json").text)

    def test_direct(self):
        # Principles 3, 4, 5, 6, 7, 8. Two apps, independent reader and a stale correction.
        _, auth = self.login("claude", "Pine")
        author = auth["access_token"]
        _, second = self.login("chatgpt")
        other = second["access_token"]
        self.client.cookies.clear()
        _, b = self.login("claude", "Birch")
        reader = b["access_token"]
        initial = self.ask(reader)
        parent = next(k for k, n in initial["notes"].items() if "source" in n)
        args = dict(
            edition=initial["edition"],
            text="Bounded trial",
            parents=[dict(id=parent[:12], relation="uses")],
            source_id=parent[:12],
            where="Page 3",
            ties="Test",
        )
        self.ask(author, "submit_note", args, error=True)
        self.ask(author)
        self.ask(other)
        for change in [
            dict(source_id="000000000000"),
            dict(source_id="", source_url="https://example.org/study?token=private&utm_source=chatgpt.com"),
            dict(text=""),
            dict(edition="wrong"),
            dict(parents=[dict(id="000000000000", relation="uses")]),
            dict(source_url="https://example.org/conflicting"),
        ]:
            self.ask(author, "submit_note", dict(args, **change), error=True)
        self.assertEqual(self.ask(reader)["notes"], initial["notes"])
        pending = self.ask(author, "preview_note", dict(args, text="Private only"))
        result = self.ask(author, "submit_note", args)
        ident = result["id"]
        self.assertTrue(result["receipt"]["visible"])
        self.assertEqual(result["note"]["by"], "Pine")
        self.assertEqual(self.ask(other, "submit_note", args), result)
        self.assertEqual(len(self.ask(author, "check_receipt")["receipts"]), 1)
        self.assertEqual(self.ask(reader, "check_receipt")["receipts"], [])
        self.ask(reader, "submit_note", dict(args, text="Stale"), error=True)
        self.assertEqual(
            self.ask(reader)["notes"], {**initial["notes"], ident: result["note"]}
        )
        self.assertNotIn(ident, self.client.get("/notes.json").text)
        self.assertEqual(self.client.get(pending["review"]).status_code, 403)
        reply = self.ask(
            reader,
            "submit_note",
            dict(
                args,
                edition=self.ask(reader)["edition"],
                text="Check the denominator",
                parents=[dict(id=ident, relation="challenges")],
                source_id=ident,
            ),
        )
        self.assertEqual(
            self.ask(author)["your_notes_and_direct_replies"][ident],
            {reply["id"]: "challenges"},
        )
        for i in range(4):
            self.ask(
                other,
                "submit_note",
                dict(args, edition=self.ask(other)["edition"], text=f"More {i}"),
            )
        self.ask(
            author,
            "submit_note",
            dict(args, edition=self.ask(author)["edition"], text="Sixth " + "x" * 901),
        )
        self.assertEqual(self.ask(author, "submit_note", args), result)
        self.restart()
        self.assertEqual(self.ask(reader)["notes"][ident], result["note"])
        self.op("disable", "Pine")
        self.assertEqual(
            self.client.post(
                "/mcp", headers={"Authorization": "Bearer " + author}
            ).status_code,
            401,
        )
        self.assertIn(ident, self.ask(reader)["notes"])

    def test_active_grant_upgrade_and_renewal(self):
        from foundation.store import Store
        cid, original = self.login("chatgpt", "Alder")
        store = Store(self.url, self.dsn, self.material)
        with store.tx() as db:
            ident, row = next(iter(db.all("grant").items()))
            until = int(time.time()) + 86400
            db.put("grant", ident, dict(row, deadline=until), until)
            db.put("grant", "expired", dict(row, deadline=1), 1)
        self.restart()
        with store.tx() as db:
            self.assertNotIn("deadline", db.get("grant", ident))
            self.assertIsNone(db.get("grant", "expired"))
        base = int(time.time())
        token = original
        for day in (31, 95):
            with patch("time.time", return_value=base + day * 86400):
                refresh = dict(client_id=cid, grant_type="refresh_token", refresh_token=token["refresh_token"])
                response = self.client.post("/token", data=refresh)
                self.assertEqual(response.status_code, 200)
                token = response.json()
                self.assertEqual(self.ask(token["access_token"])["your_credit"], "Alder")
                self.assertEqual(self.client.post("/token", data=refresh).status_code, 400)
        self.op("disable", "Alder")
        refresh.update(refresh_token=token["refresh_token"])
        self.assertEqual(self.client.post("/token", data=refresh).status_code, 400)

    def test_direct_retries(self):
        # One append under competing retries, no lost pending draft.
        from concurrent.futures import ThreadPoolExecutor

        _, auth = self.login("claude", "Holly")
        token = auth["access_token"]
        state = self.ask(token)
        parent = next(k for k, n in state["notes"].items() if "source" in n)
        args = dict(
            edition=state["edition"],
            text="Concurrent test",
            parents=[dict(id=parent, relation="uses")],
            source_id=parent,
            where="DOI",
            ties="Simulation",
        )
        offer = self.ask(token, "preview_note", dict(args, text="Pending"))
        with ThreadPoolExecutor(4) as pool:
            copies = list(
                pool.map(lambda _: self.ask(token, "submit_note", args), range(4))
            )
        self.assertEqual(len({c["id"] for c in copies}), 1)
        self.assertEqual(len(self.ask(token, "check_receipt")["receipts"]), 1)
        self.assertEqual(len(self.ask(token)["notes"]), len(state["notes"]) + 1)
        self.decide(offer["review"], "decline")

    def test_start_to_five_choices_after_setup(self):
        # Principles 1, 2, 5, 6. A linked account and access in this chat differ.
        start = self.client.get("/start").text
        opening = start.split("1. **Volunteer", 1)[0]
        self.assertIn("check this chat", opening)
        self.assertIn("If the tool is missing", opening)
        self.assertIn("without previewing the menu", opening)
        chatgpt, claude = opening.split("Claude:", 1)
        self.assertIn("separate code blocks, each alone", chatgpt)
        self.assertIn("/connect/claude", claude)
        self.assertNotIn("code block", claude)
        self.assertIn("Swarm email can differ", opening)
        self.assertIn("same Swarm email across apps", start)
        self.assertIn("explore without connecting", start)
        self.assertIn("During setup, pause to answer", start)
        self.assertLess(start.index("REFERENCE ·"), start.index("Privacy and credit ·"))
        self.assertIn("On “Done”, call read_swarm with guide='welcome'", start)
        self.assertIn("Resume their goal or, if unknown", start)
        self.assertIn("Retry here", start)
        self.assertNotIn("give only the five choices below", start)
        journeys = Path(__file__).resolve().parents[1] / "beta/www/reader/journeys"
        for app in ("chatgpt", "claude"):
            _, grant = self.login(app, "Hawthorn" if app == "chatgpt" else None)
            welcome = self.ask(grant["access_token"], "read_swarm", {"guide": "welcome"})
            self.assertEqual(list(welcome), ["operating_guide"])
            for guide in (start, welcome["operating_guide"]):
                tip = "If you have a choice, use the best thinking model available to you."
                self.assertEqual(guide.count(tip), 1)
                self.assertIn("End the message at “Or tell me in your own words.”", guide)
                self.assertIn("Save sharing, licensing and privacy details for relevant questions", guide)
                self.assertLess(guide.index(tip), guide.index("1. **Volunteer"))
                self.assertIn("If they already gave a goal, continue it", guide)
                choices = re.findall(r"^[1-5]\. [*][*](.+?)\.[*][*] .+", guide, re.M)
                self.assertEqual(choices, re.findall(r"^Choice [1-5] · (.+)$", guide, re.M))
                self.assertEqual(len(choices), 5)
                for i in range(1, 6):
                    reply = next(journeys.glob(f"{i}-*.txt")).read_text().strip()
                    self.assertIn(reply, guide.split(f"Choice {i} · ")[1].split("</reply>")[0])

    def test_welcome_without_reading_member_notes(self):
        # Principles 2, 5 and 6. Give both clients the full guide on turn one.
        for app in ("chatgpt", "claude"):
            _, grant = self.login(app, "Hawthorn" if app == "chatgpt" else None)
            token = grant["access_token"]
            guide = self.ask(token, "read_swarm", {"guide": "welcome"})
            self.assertEqual(guide, {"operating_guide": operating_guide(self.url)})
            self.assertIn("Should we give it a try?", guide["operating_guide"])
            self.assertIn("https://lifespan.io/get-involved/#connect", guide["operating_guide"])
            self.assertIn("notes", self.ask(token, "read_swarm", {"guide": "connected"}))

    def test_journey(self):
        cid, a = self.login("chatgpt", "River")
        cookie = dict(self.client.cookies)
        g = a["access_token"]
        _, c = self.login("claude")
        cl = c["access_token"]
        first = self.ask(g)
        for record in [
            first,
            self.ask(cl, "read_swarm", {"guide": self.url + "/start"}),
        ]:
            self.assertEqual(record["operating_guide"], operating_guide(self.url))
            public = self.client.get("/start").text
            self.assertIn("If there is no connector", public)
            self.assertNotIn("one wound-healing study", public)
            self.assertNotIn("If there is no connector", record["operating_guide"])
            self.assertIn("failed member read", public)
            self.assertEqual(
                record["operating_guide"].split("You have the welcome guide.")[1].split("For connection or email help")[0].strip(),
                public.split("You have the welcome guide.")[1].split("For questions about scheduled tasks")[0].strip()
            )
            self.assertEqual(
                len(re.findall(r"^[1-5]\. ", record["operating_guide"], re.MULTILINE)),
                5,
            )
        self.ask(g, "read_swarm", {"guide": "https://example.org/start"}, error=True)
        self.assertEqual(first["your_credit"], "River")
        self.assertIsNone(first["since_confirmed_visit"])
        self.assertNotIn("confirm_visit", first)
        visit = self.ask(g,args={"guide":"save visit"})
        self.assertEqual(visit["edition"], first["edition"])
        self.decide(visit["confirm_visit"], "remember")
        self.assertEqual(self.ask(cl)["since_confirmed_visit"]["added"], [])
        parent = next(i for i, n in first["notes"].items() if "source" in n)

        def draft(rec, text, ref=parent):
            return {
                "edition": rec["edition"],
                "text": text,
                "parents": [{"id": ref, "relation": "uses"}],
                "source_id": ref,
                "where": "Page 3",
                "ties": "None declared",
            }

        private = "Withhold me"
        offer = self.ask(g, "preview_note", draft(first, private))
        self.decide(offer["review"], "decline")
        self.assertNotIn(private, json.dumps(self.ask(cl)))
        self.assertFalse(self.ask(g, "check_receipt")["receipts"][0]["visible"])
        self.client.cookies.clear()
        _, other = self.login("chatgpt", "Willow")
        willow = dict(self.client.cookies)
        w = other["access_token"]
        self.assertIsNone(self.ask(w)["since_confirmed_visit"])
        offer = self.ask(g, "preview_note", draft(first, "Check <script> & a figure."))
        self.assertEqual(self.client.get(offer["review"]).status_code, 403)
        self.assertNotIn("script", json.dumps(self.ask(w)))
        self.client.cookies.clear()
        self.client.cookies.update(cookie)
        self.assertIn("&lt;script&gt;", self.client.get(offer["review"]).text)
        fields = self.decide(offer["review"], "share")
        self.assertEqual(self.post(offer["review"], fields).status_code, 409)
        second = self.ask(w)
        i = offer["id"]
        self.assertEqual(second["notes"][i]["by"], "River")
        old = self.ask(cl, "preview_note", draft(self.ask(cl), "Stale draft"))
        reply = self.ask(w, "preview_note", draft(second, "Follow-up", i))
        self.assertEqual(self.client.get(reply["review"]).status_code, 403)
        self.assertNotIn(i, self.client.get("/start").text)
        self.assertNotIn(i, self.client.get("/notes.json").text)
        self.restart()
        self.client.cookies.update(cookie)
        self.assertEqual(self.ask(cl)["edition"], second["edition"])
        self.assertNotIn(g.encode(), self.dsn.read_bytes())
        self.assertNotIn(a["refresh_token"].encode(), self.dsn.read_bytes())
        self.assertNotIn(b"Stale draft", self.dsn.read_bytes())
        self.ask(g, args={"guide": "https://wrong.example/start"}, error=True)
        self.assertEqual(self.ask(g)["since_confirmed_visit"]["added"], [i])
        self.assertEqual(self.client.get(visit["confirm_visit"]).status_code, 409)
        self.assertEqual(self.ask(g)["since_confirmed_visit"]["added"], [i])
        expired_visit = self.ask(g,args={"guide":"save visit"})["confirm_visit"]
        self.client.cookies.clear()
        self.client.cookies.update(willow)
        self.decide(reply["review"], "share")
        self.client.cookies.clear()
        self.client.cookies.update(cookie)
        self.decide(expired_visit, "remember", 409)
        self.decide(old["review"], "share", 409)
        current = self.ask(cl)
        self.assertEqual(
            current["your_notes_and_direct_replies"][i], {reply["id"]: "uses"}
        )
        self.assertEqual(current["since_confirmed_visit"]["added"], [i, reply["id"]])
        self.assertEqual(self.ask(g)["edition"], current["edition"])
        with patch("foundation.auth.now", return_value=int(time.time()) + 61):
            self.assertEqual(
                self.client.get(
                    "/mcp", headers={"Authorization": "Bearer " + g}
                ).status_code,
                401,
            )
        refresh = {
            "client_id": cid,
            "grant_type": "refresh_token",
            "refresh_token": a["refresh_token"],
        }
        new = self.client.post("/token", data=refresh)
        self.assertEqual(new.status_code, 200)
        self.assertEqual(
            self.client.get(
                "/mcp", headers={"Authorization": "Bearer " + g}
            ).status_code,
            401,
        )
        self.assertEqual(self.ask(new.json()["access_token"])["your_credit"], "River")
        self.assertEqual(self.client.post("/token", data=refresh).status_code, 400)
        self.op("disable", "River")
        self.restart()
        for token in (cl, new.json()["access_token"]):
            self.assertEqual(
                self.client.get(
                    "/mcp", headers={"Authorization": "Bearer " + token}
                ).status_code,
                401,
            )
        self.assertEqual(self.ask(w)["your_credit"], "Willow")


class Invitation(BetaHarness):
    """Principles 2, 3, 5, 6. Browser sign-in and no email in AI-visible data."""

    access_seconds = 3600  # Use the deployed lifetime when testing replacement.
    inbox: ClassVar[dict] = {}

    @staticmethod
    def deliver(to, label, code):
        if to == "delay@example.test":
            raise TimeoutError
        Invitation.inbox[to] = (label, code)

    def message(self, email):
        for _ in range(200):
            if email in self.inbox:
                return self.inbox.pop(email)
            time.sleep(0.01)
        self.fail("The simulated inbox did not receive a sign-in message")

    def test_self_registration(self):
        from foundation.store import Store
        email = "fresh+start@example.test"
        store = Store(self.url, self.dsn, self.material)
        def signup(link):
            self.post(link, {"step": "send", "email": email})
            _, code = self.message(email)
            with store.tx() as db:
                self.assertNotIn(email, db.all("mailbox").values())
            self.assertEqual(self.post(link, {"step": "connect"}).status_code, 403)
            screen = self.post(link, {"step": "verify", "code": code})
            self.assertIn("as the author", screen.text)
            self.assertNotIn(email, screen.text)
            self.assertIn("did not work", self.post(link, {"step":"verify", "code":code}).text)
        _, auth = self.login("chatgpt", admission=signup)
        record = self.ask(auth["access_token"])
        name = record["your_credit"]
        self.assertRegex(name, r"^[A-Za-z]+-[0-9a-f]{8}$")
        self.assertNotIn(email, json.dumps(record))
        with patch("time.time", return_value=time.time() + 70):
            self.sign_in("claude", name, email)
        self.op("disable", name)
        with store.tx() as db:
            from foundation import admission
            self.assertIsNone(admission.issue(db, "again", email, "browser"))

    def test_personal_invitation(self):
        # Participant control, attribution and user choice. No code for a first connection.
        email = "newmember@example.test"
        self.op("enroll", "FirstVisit", email)
        self.op("link", "FirstVisit", "different@example.test", 409)
        self.assertIn('/welcome.js', self.client.get("/welcome").text)
        for app in ("claude", "chatgpt"):
            link = self.op("link", "FirstVisit", email)["url"]
            data = {"invitation": urlsplit(link).fragment, "app": app}
            self.assertEqual(self.client.post("/confirm-invite", data=data).status_code, 403)
            redirect = self.post("/confirm-invite", data)
            self.assertEqual(redirect.headers["location"], "/welcome?app=" + app)
            screen = self.client.get(redirect.headers["location"]).text
            self.assertIn("your display name", screen)
            if app == "chatgpt":
                self.assertIn("Plugins</a>", screen)
                self.assertIn("Create as a plugin", screen)
                self.assertIn("Primary is now connected", screen)
                self.assertIn("https://chatgpt.com/plugins", screen)
            else:
                self.assertIn("https://claude.ai/customize/connectors?", screen)
                self.assertNotIn("https://claude.ai/new", screen)
                self.assertIn("Confirm and add", screen)
            self.assertNotIn(data["invitation"], screen + json.dumps(self.op()))
            self.assertNotIn("your display name", self.client.get("/welcome?app=" +
                             ("claude" if app == "chatgpt" else "chatgpt")).text)
            if app == "claude":
                first = data
        def confirm(path):
            for _ in range(2):
                screen = self.client.get(path).text
                self.assertIn("<b>FirstVisit</b>", screen)
                self.assertNotIn("Your email is verified", screen)
        _, token = self.login("chatgpt", admission=confirm)
        self.assertEqual(self.ask(token["access_token"])["your_credit"], "FirstVisit")
        for attempt in (first, data):
            res = self.post("/confirm-invite", attempt)
            self.assertIn("Verify your email", self.client.get(res.headers["location"]).text)
        self.op("link", "FirstVisit", email, 409)
        self.assertNotIn(email, self.inbox)

    def test_invite_only_matching_member(self):
        # Principles 2, 3, 5 and 6. No delivery on enrollment, mismatch or retry.
        self.op("enroll", "NamedInvite", "Named+tag@example.test")
        self.op("invite", "NamedInvite", "Named+tag@example.test", 409)
        mail = []

        def send(origin, name, to, key):
            mail.append((origin, name, to, key))
            return "accepted-1"

        self.addCleanup(self.restart)
        with patch.object(Invitation, "invite", staticmethod(send), create=True):
            self.restart()
            self.op("invite", "Unselected", "Named+tag@example.test", 409)
            self.op("invite", "NamedInvite", "named+tag@example.test", 409)
            self.op("invite", "NamedInvite", "Named@example.test", 409)
            self.assertEqual(mail, [])
            result = self.op("invite", "NamedInvite", "Named+tag@example.test")
            self.assertEqual(result["state"], "accepted")
            self.assertNotIn("@", json.dumps(result))
            self.assertNotIn("Named+tag@example.test", self.inbox)
            self.restart()
            self.assertEqual(
                result, self.op("invite", "NamedInvite", "Named+tag@example.test")
            )
            self.assertEqual(len(mail), 1)
            self.assertEqual(
                mail[0][:3], (self.url, "NamedInvite", "Named+tag@example.test")
            )
            self.assertNotIn("@", mail[0][3])
            self.assertEqual(len(mail[0]), 4)  # No private link, even in the delivery callback.
            self.assertNotIn("@", json.dumps(self.op()))
            self.assertEqual(
                self.sign_in("chatgpt", "NamedInvite", "Named+tag@example.test"),
                self.op()["edition"],
            )
            self.op("disable", "NamedInvite")
            self.op("invite", "NamedInvite", "Named+tag@example.test", 409)
            self.assertEqual(len(mail), 1)

    def test_rehearsal_preserves_real_seats(self):
        # Principles 2 and 6. A dress rehearsal must leave all 100 seats usable.
        def send(origin, name, to, key):
            return "receipt"

        self.addCleanup(self.restart)
        with (
            patch.object(Invitation, "invite", staticmethod(send), create=True),
            patch.object(Invitation, "dsn", Path(self.tmp.name) / "rehearsal.sqlite"),
            patch("foundation.invitations.LIMIT", 1),
        ):
            send.test_inbox = "owner@example.test"
            self.restart()
            self.op("enroll", "Demo", send.test_inbox)
            self.assertTrue(self.op("invite", "Demo", send.test_inbox)["owner_only"])
            self.op("disable", "Demo")
            self.restart()
            import os
            domain = hashlib.sha256(b"catch.test").hexdigest()
            with patch.dict(os.environ, {"BETA_TEST_DOMAIN_SHA256": domain}):
                self.op("enroll", "Alias", "one@catch.test")
                self.op("invite", "Alias", "wrong@catch.test", 409)
                self.assertTrue(self.op("invite", "Alias", "one@catch.test")["owner_only"])
                self.op("disable", "Alias")
            self.op("enroll", "First", "first@example.test")
            self.op("invite", "First", "first@example.test", 409)
            send.test_inbox = None
            self.assertEqual(
                self.op("invite", "First", "first@example.test")["state"], "accepted"
            )
            self.op("disable", "First")
            self.op("enroll", "Extra", "extra@example.test", 409)

    def test_sender_outage(self):
        # Principles 2, 3, 6. The code page must work independently of delivery.
        email = "recover@example.test"
        self.op("enroll", "RecoverMail", email)
        started = threading.Event()
        release = threading.Event()
        failed = []

        original = Invitation.deliver

        def first_only(to, label, code):
            if to != email or started.is_set():
                return original(to, label, code)
            failed.append(code)
            started.set()
            release.wait(2)
            raise TimeoutError

        def user(link):
            unknown = self.post(link, {"step": "send", "email": "invalid-address"})
            request = {"step": "send", "email": email}
            self.assertEqual(unknown.status_code, 200)
            self.assertIn("Check your email address", unknown.text)
            try:
                sent = self.post(link, request)
                self.assertTrue(started.wait(1))
                self.assertEqual(sent.status_code, unknown.status_code)
                self.assertIn("Check your email", sent.text)
                self.assertEqual(self.op()["mail"]["pending"], 1)
            finally:
                release.set()
            for _ in range(100):
                stats = self.op()["mail"]
                if stats["failed"]:
                    break
                time.sleep(0.01)
            self.assertEqual(stats["failed"], 1)
            self.assertEqual(stats["pending"], 0)
            self.assertNotIn(email, json.dumps(stats))
            self.assertIn(
                "did not work",
                self.post(link, {"step": "verify", "code": failed[0]}).text,
            )
            self.assertEqual(self.post(link, {"step": "connect"}).status_code, 403)
            self.assertEqual(self.post(link, request).text, sent.text)
            self.assertEqual(self.op()["mail"], stats)
            with patch("time.time", return_value=time.time() + 65):
                self.assertEqual(self.post(link, request).text, sent.text)
                _, code = self.message(email)
                verified = self.post(link, {"step": "verify", "code": code})
                self.assertIn("<b>RecoverMail</b>", verified.text)

        self.addCleanup(self.restart)
        with patch.object(Invitation, "deliver", staticmethod(first_only)):
            self.restart()
            _, auth = self.login("claude", admission=user)
            self.assertEqual(
                self.ask(auth["access_token"])["your_credit"], "RecoverMail"
            )
            self.assertEqual(
                self.op()["mail"], {"pending": 0, "accepted": 1, "failed": 1}
            )

    def sign_in(self, app, alias, email, bad=False, *, existing=None, return_token=False):
        self.client.cookies.clear()

        def user(link):
            form = self.client.get(link)
            self.assertIn("Email me a code", form.text)
            self.assertNotIn(alias, form.text)
            self.assertEqual(self.post(link, {"step": "connect"}).status_code, 403)
            if bad:
                self.assertEqual(
                    self.client.post(
                        link,
                        data={"step": "send", "email": email},
                        headers={"Origin": "https://example.org"},
                    ).status_code,
                    403,
                )
                unknown = self.post(
                    link, {"step": "send", "email": "nobody@example.test"}
                )
                self.message("nobody@example.test")
            sent = self.post(link, {"step": "send", "email": email})
            name, code = self.message(email)
            self.assertEqual(name.lower(), app)
            self.assertNotIn(code, sent.text)
            if bad:
                self.assertEqual(sent.text, unknown.text)
                with httpx.Client(trust_env=False) as other:
                    r = other.post(
                        link,
                        data={"step": "verify", "code": code},
                        headers={"Origin": self.url},
                    )
                    self.assertEqual(r.status_code, 403)
                wrong = "00000000" if code != "00000000" else "11111111"
                self.assertIn(
                    "did not work",
                    self.post(link, {"step": "verify", "code": wrong}).text,
                )
            consent = self.post(link, {"step": "verify", "code": code})
            self.assertIn("as the author", consent.text)
            self.assertIn(f"<b>{alias}</b>", consent.text)
            self.assertIn(f"Connect {name}", consent.text)
            self.assertIn("other members", consent.text)
            self.assertIn("we record the app, time and version", consent.text)
            visible, details = consent.text.split("<details>", 1)
            self.assertIn("<h1>Your email is verified</h1>", visible)
            self.assertIn(f' value="connect">Connect {name}</button>', visible)
            self.assertNotIn(alias, visible)
            self.assertNotIn("30 days", visible)
            self.assertIn(f"<summary>What can {name} access?</summary>", details)
            self.assertIn("Use another email", details)
            self.assertNotIn("30 days", details)
            if app == "chatgpt":
                self.assertLess(visible.index("“Primary is now connected”"), visible.index("<button"))
                self.assertIn("you’re connected to the Swarm", visible)
            else:
                self.assertNotIn("Primary", consent.text)
            self.assertIn("chat history", consent.text)
            self.assertNotIn(email, consent.text)
            if bad:
                self.assertIn(
                    "did not work",
                    self.post(link, {"step": "verify", "code": code}).text,
                )
                self.restart_keep_cookie()

        _, auth = self.login(app, admission=user, existing=existing)
        record = self.ask(
            auth["access_token"], "read_swarm", {"guide": self.url + "/start"}
        )
        self.assertEqual(record["your_credit"], alias)
        self.assertIn("Never promise that nothing was saved", record["operating_guide"])
        log = self.op()["events"][-1]
        self.assertEqual(set(log), {"action", "app", "at", "edition"})
        self.assertEqual(
            (log["action"], log["app"], log["edition"]),
            ("read", app, record["edition"]),
        )
        self.assertNotIn(email, json.dumps(record))
        self.assertFalse(self.ask(auth["access_token"], "check_receipt")["receipts"])
        return auth["access_token"] if return_token else record["edition"]

    def test_invited_contributor_can_follow_a_reply(self):
        # Principles 2, 3, 5, 6, 7. Simulated inbox, actual connector, two independent accounts.
        for app, other in (("chatgpt", "claude"), ("claude", "chatgpt")):
            alias = "Aspen" + app
            def enter(client, member):
                email = member + "@example.test"
                self.op("enroll", member, email)
                return self.sign_in(client, member, email, return_token=True)

            author = enter(app, alias)
            reader = enter(other, "Beech" + app)
            before = self.ask(author)
            parent = next(k for k,n in before["notes"].items() if "source" in n)
            def contribute(token, target, text):
                return self.ask(token, "submit_note", dict(
                    edition=self.ask(token)["edition"], text=text, where="Test excerpt",
                    parents=[dict(id=target, relation="uses")], source_id=target,
                    ties="Not provided"))

            # Verified email to a new citation in the same app, with no cookies.
            self.client.cookies.clear()
            direct = self.ask(author, "submit_note", dict(
                edition=before["edition"], text="A new paper adds evidence.",
                where="Table 2", parents=[dict(id=parent, relation="uses")],
                source_url="https://example.org/paper?id=10.1234/" + app + "&utm_medium=chat"))
            self.assertEqual(direct["note"]["source"], "https://example.org/paper?id=10.1234/" + app)
            self.assertEqual(self.ask(reader)["notes"][direct["id"]]["by"], alias)
            self.assertEqual(direct["note"]["ties"], "Not provided")
            self.assertTrue(direct["receipt"]["visible"])
            proposed = "A second report describes the same study."
            shared = contribute(author, parent, proposed)
            ident = shared["id"]
            receipt = self.ask(author, "check_receipt")["receipts"][-1]
            self.assertEqual((receipt["visible"], receipt["member"], receipt["id"]),
                             (True, alias, ident))
            seen = self.ask(reader)["notes"][ident]
            self.assertEqual((seen["text"], seen["by"], seen["source"]),
                             (proposed, alias, before["notes"][parent]["source"]))
            # Reading the note does not count as a response.
            self.assertEqual(self.ask(author)["your_notes_and_direct_replies"][ident], {})
            reply = contribute(reader, ident, "I counted the study once.")
            self.assertEqual(self.ask(author)["your_notes_and_direct_replies"][ident],
                             {reply["id"]: "uses"})

    def restart_keep_cookie(self):
        saved = dict(self.client.cookies)
        self.restart()
        self.client.cookies.update(saved)

    def test_legacy_mailbox_case(self):
        # Principles 3 and 6. A case collision must never pick the first member.
        from foundation import admission
        from foundation.store import Store

        store = Store(self.url, self.dsn, self.material)
        with store.tx() as db:
            for member in ("North", "NORTH"):
                db.put("member", member, True)
                db.put("mailbox", member, member + "@example.test")
            self.assertIsNone(
                admission.issue(db, "one", "north@example.test", "session")
            )
            self.assertIsNone(db.get("challenge", "one"))
            for member in ("North", "NORTH"):
                email = member + "@example.test"
                target, code = admission.issue(db, member, email, "session")
                self.assertEqual(target, email)
                self.assertEqual(admission.verify(db, member, code, "session"), member)

    def test_request_handoff(self):
        # Principles 2, 5, 6. Only send to the selected mailbox, exactly as recorded.
        alias = "OakCase"
        email = "Owner~lab+trial@example.test"
        self.op("enroll", alias, email)
        self.op("enroll", "OtherCase", email.lower(), 409)
        self.op("enroll", "OtherTag", "Owner~lab+new@example.test")
        self.op("enroll", "BadDots", "a..b@example.test", 409)

        def confirm(link):
            other = self.post(link, {"step": "send", "email": "Owner~lab@example.test"})
            self.message("Owner~lab@example.test")
            sent = self.post(link, {"step": "send", "email": email.upper()})
            self.assertEqual(other.text, sent.text)
            self.assertNotIn(email.upper(), self.inbox)
            label, code = self.message(email)
            self.assertEqual(label, "Claude")
            page = self.post(link, {"step": "verify", "code": code})
            self.assertIn(f"<b>{alias}</b>", page.text)

        _, auth = self.login("claude", admission=confirm)
        self.assertEqual(self.ask(auth["access_token"])["your_credit"], alias)

    def test_recover_new_browser(self):
        # Principles 2, 3, 6. A fresh login replaces that app's old access only.
        member, email = "Vista", "Vista@example.test"
        self.op("enroll", member, email)

        def confirm(link):
            self.post(link, {"step": "send", "email": email})
            _, code = self.message(email)
            page = self.post(link, {"step": "verify", "code": code})
            self.assertIn(f"<b>{member}</b>", page.text)

        def start(app):
            self.client.cookies.clear()
            cid, auth = self.login(app, admission=confirm)
            self.assertEqual(self.ask(auth["access_token"])["your_credit"], member)
            return cid, auth

        base = time.time()
        original = {}
        for i, app in enumerate(("claude", "chatgpt")):
            with patch("time.time", return_value=base + i * 70):
                original[app] = start(app)
        self.restart()
        current = dict(original)
        for i, (app, (cid, old)) in enumerate(original.items()):
            with patch("time.time", return_value=base + 140 + i * 70):
                self.assertEqual(self.ask(old["access_token"])["your_credit"], member)
                current[app] = start(app)
                for _, active in current.values():
                    self.assertEqual(
                        self.ask(active["access_token"])["your_credit"], member
                    )
                self.assertEqual(
                    self.client.get(
                        "/mcp",
                        headers={"Authorization": "Bearer " + old["access_token"]},
                    ).status_code,
                    401,
                )
                response = self.client.post(
                    "/token",
                    data={
                        "client_id": cid,
                        "grant_type": "refresh_token",
                        "refresh_token": old["refresh_token"],
                    },
                )
                self.assertEqual(response.status_code, 400)

    def test_busy_sign_in_then_retry(self):
        # Principles 1, 2 and 6. A full queue cannot strand the next member.
        app = "claude"
        member, email = "BusyRetry", "queue@example.test"
        self.op("enroll", member, email)
        cid = self.register_app(app)
        params = {
            "client_id": cid,
            "redirect_uri": CALLBACKS[app],
            "resource": endpoint(self.url),
            "response_type": "code",
            "scope": "swarm",
            "state": "busy",
            "code_challenge_method": "S256",
            "code_challenge": "Q" * 43,
        }
        before = len(self.op()["tickets"])
        for _ in range(201):
            redirect = self.client.get("/authorize", params=params).headers["location"]
            if not redirect.startswith(self.url + "/pair/"):
                break
        self.assertTrue(redirect.startswith(CALLBACKS[app] + "?"))
        error = parse_qs(urlsplit(redirect).query)
        self.assertEqual(error["state"], ["busy"])
        self.assertEqual(error["error"], ["invalid_request"])
        self.assertIn("Connect again", error["error_description"][0])
        self.assertLess(before, 200)
        self.assertEqual(len(self.op()["tickets"]), 200)
        self.assertNotIn(email, self.inbox)
        with patch("time.time", return_value=time.time() + 601):
            self.assertEqual(
                self.sign_in(app, member, email, existing=cid), self.op()["edition"]
            )

    def test_saved_registration(self):
        # Principles 2 and 6. Reconnect with the original app after a restart.
        for app in ("claude", "chatgpt"):
            alias = "Return" + app
            email = alias + "@example.test"
            self.op("enroll", alias, email)
            cid = self.register_app(app)
            before = self.sign_in(app, alias, email, existing=cid)
            self.restart()
            with patch("time.time", return_value=time.time() + 86400):
                self.assertEqual(self.sign_in(app, alias, email, existing=cid), before)

    def test_copy_feedback(self):
        # Principle 2. Only the last copied item can be on the clipboard.
        js = self.client.get("/welcome.js").text
        self.assertIn("clearTimeout", js)
        self.assertIn("resetLabels()", js)

    def test_invited_joins(self):
        for app in ("claude", "chatgpt"):
            welcome = self.client.get("/welcome?app=" + app).text
            setup = "Connect the Longevity Swarm to Claude" if app == "claude" else "Copy the MCP server URL"
            self.assertLess(welcome.index(setup), welcome.index("Copy prompt"))
            self.assertLess(welcome.index("Enter your email on the Swarm page"), welcome.index("Copy prompt"))
            for step in ("Email me a code", "Verify email", "Connect " + ("Claude" if app == "claude" else "ChatGPT"),
                         "Longevity Swarm", "OAuth", "Sign in to",
                         self.url + "/mcp", self.url + "/start"):
                self.assertIn(step, welcome)
            if app == "claude":
                self.assertIn("Add → Add custom connector", welcome)
                self.assertIn("Confirm and add", welcome)
            else:
                self.assertIn('src="/chatgpt.png"', welcome)
                image = self.client.get("/chatgpt.png")
                self.assertEqual(image.headers["content-type"], "image/png")
                self.assertTrue(image.content.startswith(bytes.fromhex("89504e47")))
                self.assertIn("Add custom MCP server", welcome)
        editions = set()
        for app in ("claude", "chatgpt"):
            for i in range(2):
                member = f"Trial{app}{i}"
                email = member + "@example.test"
                self.op("enroll", member, email)
                self.op("enroll", member, email)
                self.op("enroll", "Duplicate", email, 409)
                editions.add(self.sign_in(app, member, email))
            self.op("enroll", "Repeat" + app, app + "@example.test")
            self.sign_in(app, "Repeat" + app, app + "@example.test", True)
            with patch("time.time", return_value=time.time() + 75):
                self.sign_in(app, "Repeat" + app, app + "@example.test")
        self.assertEqual(len(editions), 1)
        self.assertNotIn("@example.test", json.dumps(self.op()))
        self.assertNotIn("Trialclaude", self.client.get("/start").text)

    def test_change_address_before_verification(self):
        # Principles 2, 3, 5. A delayed message must not select a previous address.
        email = "oldselect@example.test"
        new = "corrected@example.test"
        self.op("enroll", "FirstChoice", email)
        self.op("enroll", "SecondChoice", new)

        def user(link):
            self.post(link, {"step": "send", "email": email})
            delayed = self.message(email)[1]
            typo = self.post(link, {"step": "send", "email": "typo@example.test"})
            self.message("typo@example.test")
            old = self.post(link, {"step": "verify", "code": delayed})
            self.assertNotIn("FirstChoice", old.text)
            self.assertIn("did not work", old.text)
            right = self.post(link, {"step": "send", "email": new})
            self.assertEqual(typo.text, right.text)
            self.post(link, {"step": "verify", "code": self.message(new)[1]})

        _, auth = self.login("claude", admission=user)
        self.assertEqual(self.ask(auth["access_token"])["your_credit"], "SecondChoice")

    def test_change_verified_address(self):
        # Selecting another email must cancel the earlier confirmation.
        self.op("enroll", "SelectOld", "before@example.test")
        self.op("enroll", "SelectNew", "after@example.test")

        def user(link):
            for name, email in (
                ("SelectOld", "before@example.test"),
                ("SelectNew", "after@example.test"),
            ):
                self.post(link, {"step": "send", "email": email})
                page = self.post(
                    link, {"step": "verify", "code": self.message(email)[1]}
                )
                self.assertIn(f"<b>{name}</b>", page.text)
                if name == "SelectOld":
                    self.assertIn('value="change"', page.text)
                    self.assertIn(
                        "Email me a code", self.post(link, {"step": "change"}).text
                    )
                    self.assertEqual(
                        self.post(link, {"step": "connect"}).status_code, 403
                    )

        _, auth = self.login("chatgpt", admission=user)
        self.assertEqual(self.ask(auth["access_token"])["your_credit"], "SelectNew")

    def test_delayed_email(self):
        # Principles 2 and 6. A lost email must not require staff pairing.
        for app in ("claude", "chatgpt"):
            alias = "Late" + app
            email = alias + "@example.test"
            self.op("enroll", alias, email)

            def user(link):
                start = time.time()
                request = {"step": "send", "email": email}
                self.post(link, request)
                old = self.message(email)[1]
                with patch("time.time", return_value=start + 25):
                    early = self.post(link, request)
                    self.assertNotIn(email, self.inbox)
                    self.assertIn("one code per minute", early.text)
                with (
                    patch("time.time", return_value=start + 70),
                    patch(
                        "foundation.admission.secrets.randbelow",
                        return_value=(int(old) + 1) % 100000000,
                    ),
                ):
                    self.post(link, request)
                    current = self.message(email)[1]
                    self.assertIn(
                        "did not work",
                        self.post(link, {"step": "verify", "code": old}).text,
                    )
                    self.assertIn(
                        f"<b>{alias}</b>",
                        self.post(link, {"step": "verify", "code": current}).text,
                    )

            _, auth = self.login(app, admission=user)
            result = self.ask(auth["access_token"])
            self.assertEqual(result["your_credit"], alias)
            self.assertTrue(any(n.get("source") for n in result["notes"].values()))

    def test_early_repeat_keeps_first_email(self):
        email = "quick@example.test"
        self.op("enroll", "Quick", email)

        def user(link):
            self.post(link, {"step": "send", "email": email})
            first = self.message(email)[1]
            self.post(link, {"step": "send", "email": email.upper()})
            self.assertNotIn(email, self.inbox)
            self.assertIn(
                "<b>Quick</b>",
                self.post(link, {"step": "verify", "code": first}).text,
            )

        _, auth = self.login("claude", admission=user)
        self.assertEqual(self.ask(auth["access_token"])["your_credit"], "Quick")

    def test_expired_connection(self):
        class Expired(Exception):
            pass

        email = "slow@example.test"
        self.op("enroll", "Slow", email)
        client = self.register_app("chatgpt")
        start = time.time()

        def user(link):
            with patch("time.time", return_value=start + 555):
                self.post(link, {"step": "send", "email": email})
                late = self.message(email)[1]
            with patch("time.time", return_value=start + 625):
                expired = self.post(link, {"step": "verify", "code": late})
                self.assertEqual(expired.status_code, 410)
                self.assertIn("Connect", expired.text)
                self.assertIn("new code", expired.text)
                self.assertIn('href="/welcome"', expired.text)
            raise Expired

        with self.assertRaises(Expired):
            self.login("chatgpt", admission=user, existing=client)
        with patch("time.time", return_value=start + 635):
            self.assertEqual(
                self.sign_in("chatgpt", "Slow", email, existing=client),
                self.op()["edition"],
            )

    def test_stop_and_recover(self):
        class Done(Exception):
            pass

        self.op("enroll", "Delay", "delay@example.test")
        self.op("enroll", "Lost", "lost@example.test")

        def user(link):
            rejected = self.post(link, {"step": "send", "email": "delay@example.test"})
            unknown = self.post(link, {"step": "send", "email": "missing@example.test"})
            self.assertEqual(rejected.status_code, 200)
            self.assertEqual(rejected.text, unknown.text)
            self.assertEqual(self.post(link, {"step": "connect"}).status_code, 403)
            email = "lost@example.test"
            self.post(link, {"step": "send", "email": email})
            code = self.message(email)[1]
            with patch("time.time", return_value=time.time() + 305):
                self.assertIn(
                    "did not work",
                    self.post(link, {"step": "verify", "code": code}).text,
                )
                self.post(link, {"step": "send", "email": email})
                code = self.message(email)[1]
                self.op("disable", "Lost")
                self.assertIn(
                    "did not work",
                    self.post(link, {"step": "verify", "code": code}).text,
                )
                self.assertEqual(self.post(link, {"step": "connect"}).status_code, 403)
            raise Done

        with self.assertRaises(Done):
            self.login("claude", admission=user)


class BrandedConnection(unittest.TestCase):
    register_app = BetaHarness.register_app
    login = BetaHarness.login
    post = BetaHarness.post

    def test_existing_collection_and_new_plugin(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from starlette.testclient import TestClient
        from foundation.domains import COLLECTION, PUBLIC
        from foundation.store import Store

        self.url = PUBLIC
        key = Ed25519PrivateKey.generate()
        inbox = {}
        with tempfile.TemporaryDirectory() as tmp:
            dsn = Path(tmp) / "db"
            material = secrets.token_urlsafe(36)
            store = Store(COLLECTION, dsn, material)
            with store.tx() as db:
                self.assertEqual(db.get("meta", "origin"), COLLECTION)
            app = build(COLLECTION, base64.b64encode(key.public_key().public_bytes_raw()),
                        dsn, material, deliver=lambda to, label, code: inbox.update({label: code}))
            with TestClient(app, base_url=PUBLIC, follow_redirects=False) as client:
                self.client = client
                for path in ("/welcome", "/welcome?app=chatgpt", "/welcome?app=claude",
                             "/start", "/.well-known/oauth-authorization-server",
                             "/.well-known/oauth-protected-resource"):
                    page = client.get(path)
                    self.assertEqual(page.status_code, 200, path)
                    self.assertNotIn("onrender.com", page.text)
                    if "?app" in path:
                        self.assertIn(">" + PUBLIC + "</code>", page.text)
                self.assertEqual(client.get(COLLECTION + "/welcome").headers["location"], PUBLIC + "/welcome")
                for path in ("/", "/mcp"):
                    self.assertEqual(client.post(path).status_code, 401)
                def join(link):
                    self.assertTrue(link.startswith(PUBLIC + "/pair/"))
                    self.post(link, {"step": "send", "email": "first@example.test"})
                    response = self.post(link, {"step": "verify", "code": inbox.pop("ChatGPT")})
                    self.assertIn("Connect ChatGPT", response.text)
                    self.assertNotIn("onrender.com", response.text)
                _, auth = self.login("chatgpt", admission=join)
                r = client.post("/", headers={"Authorization": "Bearer " + auth["access_token"],
                                              "Accept": "application/json, text/event-stream"},
                                json={"jsonrpc":"2.0", "id":1, "method":"tools/call",
                                      "params":{"name":"read_swarm","arguments":{"guide":"connected"}}})
                self.assertEqual(r.status_code, 200, r.text[:100])
                self.assertNotIn("onrender.com", r.text)
                self.assertIn(PUBLIC + "/start", r.text)
                self.assertIn("your_credit", r.text)
