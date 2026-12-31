"""Exercise the HTTP gateway with no credentials, external requests or database."""
import sqlite3
import tempfile
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import service
import json
import html
import re

ROUTES = ("/participate", "/how-it-works", "/about")


class PublicSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = service.ThreadingHTTPServer(("127.0.0.1", 0), service.Gateway)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path):
        with urlopen("http://127.0.0.1:%d%s" % (self.server.server_port, path)) as response:
            return response.read().decode()

    def check_reader_contract(self, home, pages):
        # Compare the delivered surface to the independently documented reader decisions.
        # A functioning link can still reintroduce a retired workflow.
        for page in pages:
            nav = page.split('id="links"',1)[1].split('</div>',1)[0]
            self.assertEqual(set(re.findall(r'href="([^"]+)"',nav)), {"/how-it-works","/about"})
            self.assertNotRegex(page, r'(?i)href="/(?:projects|tasks|activity|join|compare|funding|hearing)(?:[./?#"]|$)')
        hero = home.split('<section class="sky">',1)[1].split('</section>',1)[0]
        self.assertRegex(hero, r'<p id="message">[^<]+/start</p>')
        self.assertRegex(hero, r'(?s)class="direction">[^<]+</p>\s*<p id="message">[^<]+/start</p>.*id="copy"')
        self.assertEqual(hero.count('id="copy"'),1)
        self.assertNotRegex(hero, r'(?i)<(?:details|select|form)\b')

    def test_public_security_draft(self):
        # Principles 2, 6 and 9. No sign-in or script to inspect the dated plan.
        page = self.get("/security")
        self.assertEqual(page, self.get("/security/"))
        self.assertIn('href="https://longevityswarm.com/security"', page)
        self.assertIn("Draft v0.22", page)
        self.assertNotIn("An encrypted archive also holds", page)
        self.assertIn("Older backups may contain deleted records", page)
        self.assertNotIn('class="fields"', page)
        self.assertIn('href="https://longevityswarm.com/data-model"', page)
        self.assertIn("doesn’t save your search terms", page)
        self.assertIn("no automatic deletion date", page)
        self.assertIn("last five minutes", page)
        self.assertIn("latest 200 actions", page)
        self.assertIn("can follow up by email", page)
        self.assertIn("You can volunteer your AI", page)
        self.assertIn("About Swarm Privacy and Security", page)
        self.assert_security_flow(page)

    def test_public_data_model(self):
        # Principles 2, 6 and 9. No scripts or login needed to retrieve any field.
        records = self.get("/data-model")
        self.assertEqual(records, self.get("/data-model/"))
        self.assertIn('href="https://longevityswarm.com/data-model"', records)
        self.assertIn('href="https://longevityswarm.com/security"', records)
        self.assertIn("<title>Swarm Data Model</title>", records)
        self.assertIn("<h1>Swarm Data Model</h1>", records)
        self.assertNotRegex(records, r"(?i)<(script|form|iframe|blockquote)\b")
        self.assertIn("posts shared only with early members", records)
        self.assertIn("draft ID and collection version", records)
        ids = re.findall(r' id="([^"]+)"', records)
        self.assertEqual(len(ids), len(set(ids)))
        for target in re.findall(r'href="#([^"]+)"', records):
            self.assertIn(target, ids)
        for removed in ("GitHub pilot", "Research history", "test mailing"):
            self.assertNotIn(removed, records)
        for term in ("don’t record the AI model", "no automatic deletion date",
                     "We don’t look up your employer or investments", "LRI doesn’t verify disclosures",
                     "We can’t verify that it did", "your AI to show you all fields"):
            self.assertIn(term, records)
        # Public credit, email, publishing and feedback use different stored keys.
        groups = re.findall(r'<table class="fields" aria-labelledby="([a-z-]+)"[^>]*>(.*?)</table>', records, re.S)
        self.assertEqual(len(groups), 24)
        fields = {}
        all_names = {}
        for group, body in groups:
            labels = ["What it is", "Why we keep it", "Who can see it", "How long it stays"]
            self.assertEqual(re.findall(r'<th scope="col"[^>]*>(.*?)</th>', body),
                             ["Field name", *labels])
            names = []
            for row in re.findall(r'<tr role="row" id="[^"]+">(.*?)</tr>', body.split("<tbody")[1], re.S):
                field, = re.findall(r'<th scope="row"[^>]*><code>([a-z_0-9.-]+)</code></th>', row)
                cells = re.findall(r'<td role="cell"><span aria-hidden="true">(.*?)</span>([^<]+)</td>', row)
                self.assertEqual([label for label, _ in cells], labels)
                fields[group, field] = [v for _, v in cells]
                self.assertTrue(all(content.strip() for _, content in cells))
                names.append(field)
            self.assertTrue(names)
            self.assertEqual(len(names), len(set(names)))
            all_names[group] = set(names)
        self.assertEqual(all_names["public-fields"],
                         {"notes", "question", "text", "by", "source", "where", "links", "ties"})
        self.assertEqual(all_names["private-fields"], {"member", "mailbox", "disabled", "grant.app"})
        for group, required in {
            "feedback-fields": {"feedback.message", "feedback.swarm_name", "feedback.app", "feedback.at", "event.action"},
            "post-fields": {"receipt.decision", "receipt.id", "receipt.at", "joined.version", "joined.digest"},
            "read-fields": {"seen.edition", "marker.edition", "marker.seq"},
            "signin-fields": {"grant.client", "grant.terms", "grant.refresh", "challenge.destination"},
            "signup-fields": {"requests.email", "requests.roles", "confirmations.state"},
            "account-fields": {"census.connected_at", "census.disabled_at"},
            "case-fields": {"affected_id", "action", "reason", "outcome"},
        }.items():
            self.assertTrue(required <= all_names[group])
        self.assertIn("seen.private_run", records)
        self.assertIn("We no longer use it.", records)
        self.assertNotIn("visit.nonce", records)
        self.assertIn("Remember this visit", records)
        # All 180 names from the combined page must stay discoverable.
        prior = set("""action active_link affected_id at baseline.credit baseline.edition baseline.library_references
baseline.questions baseline.records baseline.research_notes browser.member by case census.connected_at
census.disabled_at census.legacy_connected census.observed_at challenge.browser challenge.code challenge.destination challenge.expires
challenge.left challenge.member client.client_id client.client_id_issued_at client.client_name client.client_secret client.client_secret_expires_at
client.client_uri client.contacts client.grant_types client.issuer client.jwks client.jwks_uri client.logo_uri
client.policy_uri client.redirect_uris client.response_types client.scope client.software_id client.software_version client.token_endpoint_auth_method
client.tos_uri code.app code.client code.expires code.member code.terms code.verified_email
confirmations.attempted confirmations.email confirmations.state context context.archive context.caution context.disclosure
context.findings context.journal_locations context.kind context.notice context.notice_scope context.overlap context.ties
context.use context.version cooldown credit disabled disconnect.app disconnect.confirmation
disconnect.member disconnect.snapshot edition event.action event.app event.at event.edition
evidence_reference feedback.app feedback.at feedback.message feedback.swarm_name grant.access grant.app
grant.callback_origin grant.client grant.expires grant.member grant.refresh grant.terms invitation.accepted_at
invitation.at invitation.key invitation.owner_only invitation.receipt invitation.state invitation.test invitation_link
joined joined.action joined.app joined.at joined.digest joined.member joined.version
ledger.body ledger.confirmed ledger.n license license_url links mailbox
marker.count marker.edition marker.seq member member_donations notes notices.provider_id
notices.started notices.token operator outcome params.code_challenge params.redirect_uri params.redirect_uri_provided_explicitly
params.resource params.scopes params.state private_beta.data private_beta.id private_beta.kind private_beta.seq
private_beta.until_at question reason receipt.app receipt.at receipt.decision receipt.edition
receipt.id receipt.license receipt.member receipt.terms_event receipt.terms_version receipt.visible reference_ids
requests.created requests.email requests.receipt requests.roles retention_review reuse.bundle reuse.history
reuse.history_digest reuse.projected_ids reuse.protocol scope seen.app seen.context seen.edition
seen.member seen.private_run seen.seq selection.app selection.claim selection.member source
text ticket.app ticket.client ticket.member ticket.notice ticket.pending_claim ticket.terms
ticket.verified_browser ties url watermark.tip where""".split())
        self.assertFalse(prior - set.union(*all_names.values()))
        for group in ("public-fields", "context-fields", "collection-fields"):
            for name in all_names[group]:
                self.assertEqual(fields[group, name][2], "Anyone")
        for group, name, access, duration in (
            ("private-fields", "mailbox", "masked", "disabled"),
            ("feedback-fields", "feedback.message", "LRI", "No automatic deletion"),
            ("feedback-fields", "event.action", "LRI", "7 days"),
            ("read-fields", "seen.edition", "You and LRI", "disconnected"),
            ("signin-fields", "challenge.code", "You and LRI", "5 minutes"),
            ("signin-fields", "grant.access", "LRI", "one hour"),
            ("setup-fields", "code.expires", "LRI", "90 seconds"),
            ("signup-fields", "_attempts", "LRI", "5-minute"),
            ("members-fields", "newly_connected", "Members", "No automatic deletion"),
            ("outreach-fields", "invited_unique", "LRI", "No automatic deletion"),
        ):
            _, _, audience, kept = fields[group, name]
            self.assertIn(access, audience)
            self.assertIn(duration, kept)

    def assert_security_flow(self, page):
        for tag in ("title", "h1"):
            self.assertIn(f"<{tag}>About Swarm Privacy and Security</{tag}>", page)
        self.assertIn("can follow up by email", page)
        self.assertNotIn("without your Swarm name", page)
        self.assertIn('<time datetime="2026-12-31">December 31, 2026</time>', page)
        self.assertEqual(page.count("<h2"), 6)
        intro = page.split('<nav aria-label="Security questions">', 1)[0]
        opening, summary = intro.split("</h1>", 1)[1].split("<h2>In summary</h2>", 1)
        paragraphs = re.findall(r"<p>(.*?)</p>", opening)
        self.assertEqual(len(paragraphs), 3)
        self.assertIn("volunteer your AI", paragraphs[0])
        self.assertIn("what your AI can already access", paragraphs[1])
        self.assertIn("control over how you participate", paragraphs[2])
        self.assertTrue(summary.strip().startswith("<ol>"))
        self.assertEqual(intro.count("<li>"), 4)
        for phrase in ("search terms", "Anyone can copy", "Ask your AI", "Verify for yourself"):
            self.assertIn(phrase, intro)
        search, post = page.split('<dl class="flow">', 1)[1].split("</dl>", 1)[0].split("<dt>When you post</dt>")
        self.assertIn("<dt>When you search</dt>", search)
        self.assertIn("don’t publish your search", search)
        self.assertIn("your post and your Swarm name", post)
        self.assertIn("public collection", post)
        for phrase in ("tree name", "Can LRI link my Swarm name to my email?</strong> Yes.",
                       "administrators with access", "We don’t publish your sign-in email",
                       "Expect errors and AI slop", "original study", "seven days",
                       "Planned improvements", "mailto:support@lifespan.io", "our code",
                       "blob/main/REVIEW.md", "blob/main/VERIFY.md", "mcp.longevityswarm.com/data.json",
                       "We can’t verify that it asked", "run your own copy", "your own security controls",
                       "we run the Longevity Swarm", "save the terms in the Swarm database", "Does deleting my chat remove my post?",
                       "One identifying detail", "What information does LRI keep?"):
            self.assertIn(phrase, page)
        questions = re.findall(r'<h2 id="([a-z-]+)">([^<]+[?])</h2>', page)
        self.assertEqual(len(questions), 5)
        self.assertEqual(len(dict(questions)), 5)
        nav = page.split('<nav aria-label="Security questions">')[1].split('</nav>')[0]
        self.assertEqual(re.findall(r'<a href="#([a-z-]+)">([^<]+)</a>', nav), questions)
        self.assertIn("Show me my Swarm account report", page)
        self.assertIn("Disconnect every AI application from my Swarm account", page)
        self.assertIn("Review before sharing is the default", page)
        self.assertEqual(page.count('<dl class="flow">'), 1)
        table = page.split('<table aria-labelledby="risks"', 1)[1].split("</table>", 1)[0]
        self.assertEqual(re.findall(r'<th scope="col"[^>]*>(.*?)</th>', table),
                         ["Risk", "How LRI reduces it", "What you can do"])
        rows = re.findall(r'<tr[^>]*>(.*?)</tr>', table.split("</thead>")[1], re.S)
        self.assertEqual(len(rows), 10)
        data_use, = [row for row in rows if ">Unclear data use</th>" in row]
        safeguards = data_use.split("</td>", 1)[0]
        self.assertIn('<a href="https://github.com/kevindewalt/longevity-swarm">our code</a>', safeguards)
        self.assertIn('<a href="https://longevityswarm.com/data-model">Swarm Data Model</a>', safeguards)
        self.assertNotIn("questions.txt", table)
        for row in rows:
            self.assertEqual(row.count('<th scope="row"'), 1)
            self.assertEqual(row.count('<td '), 2)
            self.assertEqual(re.findall(r'<span aria-hidden="true">(.*?)</span>', row),
                             ["How LRI reduces it", "What you can do"])
        for phrase in ("no direct access", "instructions hidden in posts", "exact post",
                       "We receive your search terms to answer your request.",
                       "We don’t publish them or save them in the Swarm database.",
                       "ask your AI to use general search terms.", "our code", "data.json",
                       "can reveal differences", "Connecting schedules nothing", "private report",
                       "share automatically", "Your AI can’t replace that credit with your real name"):
            self.assertIn(phrase, table)
        self.assertIn("consider letting you remove your email", page)
        # The personal comparison comes first. Checking sources is optional.
        self.assertIn('href="#starter-prompt"', intro)
        self.assertEqual(page.count('id="starter-prompt"'), 1)
        self.assertEqual(page.count("<blockquote>"), 1)
        prompt = page.split('id="starter-prompt"')[1].split("<blockquote>")[1].split("</blockquote>")[0]
        self.assertNotIn("<", prompt)
        version = re.search(r"Draft v([0-9.]+)", page)[1]
        for route in ("security", "data-model"):
            path = f"/{route}?v={version}"
            self.assertIn("https://longevityswarm.com" + path, prompt)
            self.assertIn("Draft v" + version, self.get(path))
        self.assertIn("version printed on the page", prompt)
        self.assertIn("paste the current policy", prompt)
        self.assertEqual(re.findall(r"https://[a-z./-]+[a-z]", prompt), [
            "https://longevityswarm.com/security", "https://longevityswarm.com/data-model",
            "https://github.com/kevindewalt/longevity-swarm", "https://mcp.longevityswarm.com/questions.txt"])
        steps = ["Ask one short question", "Wait for my answer", "Don’t use memories",
                 "what my AI could pass along", "Say if you can’t tell", "private giving plans", "one precaution",
                 "without changing settings", "Offer to check", "Only if I say yes",
                 "raw GitHub source", "what you couldn’t verify", "Don’t request browser access"]
        positions = [prompt.index(step) for step in steps]
        self.assertEqual(positions, sorted(positions))
        self.assertNotRegex(page, r"(?i)<(script|form|iframe)\b")
        for obsolete in ("browser review", "private preview", "sharing decisions", "The review window lasts", "Last version read.", "as the operator.",
                         "Public record", "Your AI provider may keep your chat.",
                         "A post could tell everyone.", "It doesn’t assess the accuracy"):
            self.assertNotIn(obsolete, page)
        self.assertIn("@font-face", self.get("/security.css"))

    def test_reader_contract(self):
        home = self.get("/participate")
        self.check_reader_contract(home,[self.get(route) for route in ROUTES])
        def check_prompt_style(css):
            block = re.search(r"\.invitation #message\s*\{([^}]+)\}", css).group(1)
            self.assertIn("monospace", block)
            self.assertIn("border:", block)
            self.assertIn("overflow-wrap:anywhere", block)

        css = self.get("/beta.css")
        check_prompt_style(css)
        with self.assertRaises(AssertionError):
            check_prompt_style(css.replace("monospace", "sans-serif"))
        # Negative controls are in memory. Never edit the site to run them.
        for label,bad in (
            ("working old footer link",home.replace("</footer>",'<a href="/projects#walking">Explore</a></footer>')),
            ("role gate",home.replace('<p id="message">','<select></select><p id="message">')),
            ("separate URL",home.replace("Follow the instructions at", "</p><small>Follow the instructions at")),
            ("missing start",home.replace('id="copy"','id="other"')),
            ("new navigation category",home.replace('href="/about"','href="/research"')),
        ):
            with self.subTest(label=label), self.assertRaises(AssertionError):
                self.check_reader_contract(bad,[bad])

    def test_shared_shell(self):
        for path in ROUTES:
            with self.subTest(path=path):
                page = self.get(path)
                self.assertIn('class="mast"', page)
                self.assertIn('href="/about">About</a>', page.split("</header>", 1)[0])
                self.assertIn('class="end"', page)
                self.assertIn('id="content"', page)
                self.assertNotIn("<!--prompt-->", page)
                footer = page.split('<footer class="end">', 1)[1].split("</footer>", 1)[0]
                self.assertNotRegex(page, r'href="/(?:join|tasks|activity|projects|funding|compare|hearing)\b')
                self.assertNotRegex(page, r'(?i)\b(projects?|open tasks?|assignments?|leaderboard|funding brief)\b')
                self.assertEqual(page.count('<h1'), 1)
                self.assertIn('href="/how-it-works">How it works</a>', page)
                self.assertNotIn("A project proposed to", footer)
                self.assertNotIn("board preview", page.lower())
                self.assertNotIn("AI-assisted summaries", footer)
                self.assertNotIn('href="https://github.com/example-org/research-pilot"', page)

    def test_about(self):
        home = self.get("/participate")
        self.assertIn('id="copy"', home)
        self.assertNotIn('href="/guiding-principles"', home)
        about = self.get("/about")
        self.assertEqual(about, self.get("/about/"))
        self.assertEqual(about, self.get("/guiding-principles"))
        def check_about(page):
            motivation, sep, rest = page.partition('<h2 id="principles">Guiding principles')
            self.assertTrue(sep)
            self.assertIn("Bring the world’s minds together to <span>solve aging.</span>", motivation)
            self.assertIn("operates this site", motivation)
            self.assertTrue(rest.startswith("</h2>") and rest[5:].lstrip().startswith("<ol"))
            for term in ("their own AI", "donor", "volunteer", "researcher", "investor", "founder"):
                self.assertIn(term, motivation)
            self.assertNotIn('href="/research/', motivation)
            _, sep, model = rest.partition("<h2>Under the hood</h2>")
            self.assertTrue(sep)
            # Principles 2, 6 and 9. A valid pilot link still gives the wrong collection.
            self.assertIn("Ask your AI",model)
            self.assertIn('href="https://mcp.longevityswarm.com/welcome"',model)
            self.assertNotRegex(page,r'href="/(?:start|notes.json|protocol.txt|participate)"|how-it-works.txt')

        check_about(about)
        for broken in (about.replace("Guiding principles</h2>", "Guiding principles</h2><p>These guide what we build.</p>"),
                       about.replace("founder", ""), about.replace('https://mcp.longevityswarm.com/welcome','/notes.json'),
                       about.replace("operates this site", "")):
            with self.assertRaises(AssertionError):
                check_about(broken)
        import re
        doc = (Path(__file__).resolve().parents[2] / "docs" / "principles.md").read_text()
        names = re.findall(r"^\d+\. \*\*(.*?)\.\*\*", doc, re.M)
        self.assertEqual(len(names), 9)
        self.assertEqual(names[-1], "Make the knowledge open. Make participation accountable")
        self.assertEqual(re.findall(r"<h3>(.*?)</h3>", about), names)
        for text in ("root causes of aging", "their own AI", "time, money and research",
                     "Lifespan Research Institute", "operates this site", "https://lifespan.io/about-us/#mission"):
            self.assertIn(text, about)

    def test_workflow(self):
        homepage = self.get("/participate")
        self.assertNotIn('id="workflow"', homepage)
        self.assertNotIn('/workflow.css', homepage)
        self.assertIn('href="/how-it-works">How it works</a>', homepage)
        page = self.get("/how-it-works")
        self.assertEqual(page, self.get("/how-it-works/"))
        self.assertIn('href="/workflow.css"', page)
        self.assertEqual(page.count("<h1"), 1)
        # Principles 2, 3, 5 and 6. Preserve choice and direct the visitor to their own AI.
        for phrase in ("their own AI", "Ask ChatGPT or Claude", "You choose whether to investigate",
                       "you decide whether to donate", "your Swarm name", "Ask your AI how the Swarm works",
                       'id="post"', 'id="share"', 'href="https://mcp.longevityswarm.com/welcome"',
                       'href="https://mcp.longevityswarm.com/data.json"', "without an account"):
            self.assertIn(phrase,page)
        self.assertNotRegex(page.split("<footer", 1)[0], r'how-it-works.txt|onrender.com|href="/research|/participate|GitHub|Get the prompt')

    def test_agency(self):
        for call in ("fetch(", "XMLHttpRequest", "sendBeacon", "localStorage", ".innerHTML"):
            self.assertNotIn(call, self.get("/beta.js"))
        from urllib.error import HTTPError
        with self.assertRaises(HTTPError) as closed:
            self.get("/atlas.js")
        self.assertEqual(closed.exception.code, 404)
        for path in ("/", "/media", *ROUTES):
            self.assertNotIn("atlas.js", self.get(path))

    def test_security_and_source_footers(self):
        for route in ("/", "/media", *ROUTES):
            with self.subTest(route=route):
                footer = self.get(route).split("<footer", 1)[1].split("</footer>", 1)[0]
                self.assertEqual(footer.count('<a href="/security">Security and Privacy</a>'), 1)
                self.assertEqual(footer.count('<a href="/data-model">Swarm Data Model</a>'), 1)
                self.assertLess(footer.index('/security'), footer.index('/data-model'))
                self.assertLess(footer.index('/data-model'), footer.index('github.com'))
                self.assertEqual(footer.count('<a href="https://github.com/kevindewalt/longevity-swarm">GitHub</a>'), 1)
                self.assertEqual(footer.count("github.com"), 1)

    def test_page_destinations(self):
        import re
        from urllib.parse import parse_qs, urljoin, urlsplit

        routes = ("/", "/media", *ROUTES)
        pages = {route: self.get(route) for route in routes}
        pages["/security"] = self.get("/security")
        pages["/data-model"] = self.get("/data-model")
        public = Path(__file__).resolve().parents[1] / "www"
        for route in routes:
            page = pages[route]
            with self.subTest(route=route):
                self.assertIn('name="description"', page)
                ids = re.findall(r' id="([^"]+)"', page)
                self.assertEqual(len(set(ids)), len(ids))
                for target in re.findall(r'(?:aria-controls|data-record)="([^"]+)"', page):
                    self.assertIn(target, ids)
                for href in re.findall(r' (?:href|src)="([^"]+)"', page):
                    url = urlsplit(urljoin(route, href))
                    if route == "/media" and href == "mailto:media@lifespan.io":
                        continue
                    if url.scheme:
                        self.assertEqual(url.scheme, "https")
                        continue
                    if url.path in ("/api/tasks", "/api/activity", "/start"):
                        continue
                    if url.path not in pages:
                        self.assertTrue((public / url.path.lstrip("/")).is_file(), href)
                        continue
                    for marker in [url.fragment, *parse_qs(url.query).get("source", [])]:
                        if marker:
                            self.assertIn(f'id="{marker}"', pages[url.path], href)
    def test_homepage_preview(self):
        head = self.get("/").split("</head>", 1)[0]
        site = "https://longevityswarm.com/"
        self.assertIn(f'<link rel="canonical" href="{site}">', head)
        self.assertNotIn("onrender.com", head)
        self.assertIn('property="og:title" content="The Longevity Swarm"', head)
        self.assertIn(f'property="og:url" content="{site}"', head)
        self.assertIn(f'property="og:image" content="{site}swarm-share.png"', head)
        self.assertIn('property="og:image:width" content="1200"', head)
        self.assertIn('property="og:image:height" content="630"', head)
        with urlopen(f"http://127.0.0.1:{self.server.server_port}/swarm-share.png") as response:
            self.assertEqual(response.headers.get_content_type(), "image/png")
            image = response.read()
            self.assertEqual(image[-8:-4], b"IEND")
            self.assertEqual(image[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(int.from_bytes(image[16:20], "big"), 1200)
            self.assertEqual(int.from_bytes(image[20:24], "big"), 630)

    def test_invitation(self):
        for path in ("/participate", "/participate/"):
            page = self.get(path)
            self.assertNotIn('content="<a',page)
            self.assertEqual(page.count('id="copy"'), 1)
            self.assertIn('src="/beta.js"', page)
            self.assertIn('<p id="message">Use the Longevity Swarm connection to ask me what I want to accomplish. Follow the instructions at https://mcp.longevityswarm.com/start</p>', page)
            self.assertIn("Already connected? Copy this prompt and paste it into ChatGPT or Claude", page)
            self.assertNotIn("aria-pressed=", page.split('class="invitation"')[1].split('</section>')[0])
            self.assertNotIn("/protocol.txt", page)

    def test_retired_pilot(self):
        from urllib.error import HTTPError
        for path in ("/api/activity", "/api/tasks", "/api/v1/me", "/notes.json", "/research.json"):
            with self.assertRaises(HTTPError) as denied:
                self.get(path)
            self.assertEqual(denied.exception.code, 410)
        for path in ("/research", "/research/old", "/activity"):
            self.assertEqual(self.get(path), self.get("/"))
        self.assertEqual(json.loads(self.get("/healthz")), {"status":"ready"})
        with patch.object(service, "ready", return_value=False):
            with self.assertRaises(HTTPError) as down:
                self.get("/healthz")
            self.assertEqual(down.exception.code, 503)
