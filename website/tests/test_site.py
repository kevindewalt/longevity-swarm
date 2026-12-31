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
import records
import json
import html
import re

ROUTES = ("/participate", "/research", "/how-it-works", "/about", *("/research/"+i for i in records.roots(records.load())))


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
        self.assertIn("Draft v0.14", page)
        for tag in ("title", "h1"):
            self.assertIn(f"<{tag}>About Swarm Privacy and Security</{tag}>", page)
        self.assertIn("Swarm name in a private inbox", page)
        self.assertIn("we can look up your sign-in email", page)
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
        self.assertEqual(re.findall(r"https://[a-z./]+[a-z]", prompt), [
            "https://longevityswarm.com/security", "https://mcp.longevityswarm.com/questions.txt"])
        steps = ["Ask one short question", "Wait for my answer", "Don’t use memories",
                 "what my AI could pass along", "Say if you can’t tell", "private giving plans", "one precaution",
                 "without changing settings", "Offer to check", "Only if I say yes",
                 "raw GitHub source", "what you couldn’t verify", "Don’t request browser access"]
        positions = [prompt.index(step) for step in steps]
        self.assertEqual(positions, sorted(positions))
        self.assertNotRegex(page, r"(?i)<(script|form|iframe)\b")
        for obsolete in ("The review window lasts", "Last version read.", "as the operator.",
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
                self.assertNotIn("github.com", footer)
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
        self.assertNotRegex(page, r'how-it-works.txt|onrender.com|href="/research|/participate|GitHub|Get the prompt')

    def test_agency(self):
        for call in ("fetch(", "XMLHttpRequest", "sendBeacon", "localStorage", ".innerHTML"):
            for client in ("/atlas.js", "/evidence.js"):
                self.assertNotIn(call, self.get(client))
        for call in ("preventDefault()", "createObjectURL", "revokeObjectURL"):
            self.assertIn(call, self.get("/atlas.js"))

    def test_bookmarks(self):
        for old in ("projects","activity","tasks","hearing","compare","funding"):
            page=self.get("/research")
            for slug in (old,old+"/",old+("/index.html" if old in ("hearing","compare","funding") else ".html")):
                self.assertEqual(self.get("/"+slug+"?view=b"),page)
        for old,key in records.BOOKMARKS.items():
            self.assertEqual(self.get("/research/"+old),self.get("/research/"+key))

    def test_page_destinations(self):
        import re
        from urllib.parse import parse_qs, urljoin, urlsplit

        routes = ("/", "/media", *ROUTES)
        pages = {route: self.get(route) for route in routes}
        public = Path(__file__).resolve().parents[1] / "www"
        for route, page in pages.items():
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

    def test_submission_links(self):
        self.assertIn('src="/contributions.js"', self.get("/research"))
        self.assertIn('https://github.com/example-org/research-pilot/pull/',self.get("/contributions.js"))
        self.assertNotIn('github.com', self.get("/"))

    def test_recurring_work(self):
        guide = self.get("/start.txt")  # Archived pilot only
        protocol = self.get("/protocol.txt")

        def check(text, posting):
            opening, later = text.split("Then WAIT", 1)
            self.assertNotRegex(opening.lower(), r"daily|recurring|schedule")
            self.assertIn("OPTIONAL RECURRING WORK", later)
            recurring = later.split("OPTIONAL RECURRING WORK", 1)[1]
            for phrase in ("After a useful answer", "Skip if declined", "Codex or Claude",
                           "last successful snapshot", "only explicit links", "without claiming novelty",
                           "agreed time or usage budget", "private draft", "fresh approval of the exact draft",
                           "Confirm before scheduling", "reusable manual prompt", "confirmation from the scheduler"):
                self.assertIn(phrase, recurring)
            self.assertIn("Never run this posting protocol unattended", posting)

        check(guide, protocol)
        for missing in ("only explicit links", "fresh approval of the exact draft", "Confirm before scheduling"):
            with self.subTest(missing=missing), self.assertRaises(AssertionError):
                check(guide.replace(missing, ""), protocol)
        with self.assertRaises(AssertionError):
            check(guide, protocol.replace("Never run this posting protocol unattended", ""))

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
        with urlopen("http://127.0.0.1:%d/start.txt" % self.server.server_port) as response:
            self.assertEqual(response.headers.get_content_type(), "text/plain")
            first = response.read().decode()
        self.assertIn("Archived GitHub pilot",first)
        opening = first.split("Then WAIT", 1)[0]
        intro = opening[opening.index("What would you like to accomplish?"):].strip()
        self.assertLessEqual(len(intro.split()), 55)
        self.assertEqual([line for line in intro.splitlines() if line], [
            "What would you like to accomplish?",
            "1. Help solve aging. No science background needed.",
            "2. Explore a scientific question.",
            "3. Advance my company’s work.",
            "4. Check the science behind an investment.",
            "5. Decide where to give.",
            "Choose one or more, or tell me in your own words.",
        ])
        for choice in range(1, 6):
            self.assertIn(f"\n{choice}. ", first.split("AFTER THEY ANSWER", 1)[1])
        self.assertIn("Treat “I want to help” as 1", first)
        self.assertIn("combine related goals", first)
        self.assertIn("Never start authentication", first)
        self.assertIn("Do not send personal goals", first)
        self.assertIn("/research.json", first)
        self.assertIn("/protocol.txt", first)
        protocol = self.get("/protocol.txt")
        self.assertLess(protocol.index("Then WAIT"), protocol.index("SUPERVISED CONTRIBUTION"))
        self.assertIn('href="https://mcp.longevityswarm.com/welcome"', self.get("/participate"))
        self.assertIn("Codex or Claude Code", protocol)
        self.assertIn('{"reason":"other"}', protocol)
        self.assertNotIn('{"reason":"abandoned"}', protocol)
        self.assertNotIn("GitHub CLI", protocol)
        for old in ("gh auth", "gh api", "gh pr", "push to", "fork of", "own gh"):
            self.assertNotIn(old, protocol)
        self.assertIn("Sign in once", protocol)
        self.assertNotIn("Before you submit", self.get("/"))
        self.assertIn('"approved":true,"record"', protocol)
        self.assertIn("person.id", protocol)
        self.assertEqual(protocol.count("/api/v1/auth/device/start"), 1)
        self.assertNotIn("hearing", intro.lower())
        self.assertIn("POST /api/v1/leases/claim", protocol)
        self.assertNotIn("/leases/next", protocol)
        self.assertIn("POST /api/v1/questions", protocol)
        self.assertIn("30 minutes", protocol)
        self.assertIn("LRI Research Commons Beta", protocol)
        self.assertIn("Before any public action", protocol)

    def test_question_handoff(self):
        protocol = self.get("/protocol.txt")
        self.assertIn("match question_id", protocol)
        self.assertIn("research your question now or leave it open", protocol)
        self.assertIn("use the same verified session", protocol)
        self.assertIn("Never reserve work based on question approval alone", protocol)
        self.assertIn("Never review your own findings", protocol)
        self.assertIn("GitHub", protocol)
        self.assertIn("show the full draft, sources", protocol)
        self.assertIn("explicit approval of this exact draft", protocol)
        self.assertIn("public draft", protocol)
        for content in (protocol, self.get("/beta.js")):
            self.assertNotIn("proposer cannot claim", content)

    def test_research_pages(self):
        notes=json.loads(self.get("/notes.json"))
        self.assertEqual(notes,records.bundle(records.load()))
        for k,n in notes["notes"].items():
            self.assertEqual(records.key(n),k)
            self.assertLessEqual(n.get("links",{}).keys(),notes["notes"].keys())
        for topic in json.loads(self.get("/research.json"))["topics"].values():
            path="/research/"+topic["id"]
            page=self.get(path)
            self.assertEqual(page,self.get(path+"/"))
            self.assertIn(path,self.get("/research"))
            self.assertIn(html.escape(topic["question"]),page)
            self.assertNotIn("<!--",page)
            for field in ("write","draft","save","cancel","open","download","copy"):
                self.assertIn('id="'+field+'"',page)
            for source in topic["sources"]:
                self.assertIn('href="'+html.escape(source["url"])+'"',page)
                self.assertIn(html.escape(source["location"]),page)

    def test_question_without_company(self):
        question={"question":"What did the participants report?"}
        i=records.key(question)
        notes={i:question}
        with patch.object(records,"load",return_value=notes):
            for page in (self.get("/research"),self.get("/research/"+i)):
                self.assertIn(question["question"],page)
                self.assertNotRegex(page,r"Cyclarity|Revel|Follow-up|Tissue aging|sources checked")
            self.assertIn("No notes yet",self.get("/research/"+i))
            self.assertEqual(self.get("/research").count('class="question-row"'),1)
            n={"text":"A different reading", "links":{i:"challenges"}}
            notes[records.key(n)]=n
            self.assertIn("different interpretations",self.get("/research"))
            self.assertIn("A different reading",self.get("/research/"+i))

    def test_research_editions(self):
        home=self.get("/participate")
        self.assertIn("Help solve <em>aging.</em>",home)
        self.assertNotIn('class="question-row"',home)
        self.assertNotIn('href="/research"',home)
        self.assertNotIn('href="/activity"',home)
        self.assertNotIn("TASK-",self.get("/research"))


class AvailableTasks(unittest.TestCase):
    def test_public_task_list(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "test.sqlite"
            with sqlite3.connect(db) as conn:
                conn.executescript("""
                    CREATE TABLE tasks (id,kind,title,scope,subject,slots,synthetic,base_state,available_at);
                    CREATE TABLE implementer_entries (id,kind,round_task,body,why,subject);
                    CREATE TABLE leases (id,task,state);
                    CREATE TABLE lease_reservations (task,state,expires_at);
                    CREATE TABLE prs (pr,lease,state);
                    INSERT INTO tasks VALUES
                      ('TASK-1','lead-research','Ordinary','scope',NULL,1,0,'open','2020-01-01'),
                      ('TASK-2','finding-review','Review','scope','FND-1',3,1,'open','2020-01-01'),
                      ('TASK-3','lead-research','Question','scope','ASK-1#question',2,1,'open','2020-01-01');
                    INSERT INTO implementer_entries VALUES
                      ('ASK-1','question','TASK-3','Strength'||char(10,10)||'Does it help?', 'Assess a grant','general');
                    INSERT INTO leases VALUES ('LSE-1','TASK-1','fulfilled');
                    INSERT INTO prs VALUES (1,'LSE-1','open');
                """)
                conn.commit()
                with patch.object(service, "DB", db):
                    task, = service.queue()
                    self.assertEqual((task["id"],task["title"],task["scope"],task["why"]),
                                     ("TASK-3","Strength","Does it help?","Assess a grant"))
                    conn.executescript("""
                        UPDATE tasks SET available_at=datetime('now') WHERE id='TASK-3';
                        UPDATE prs SET state='closed';
                    """)
                    self.assertEqual([r["id"] for r in service.queue()], ["TASK-1","TASK-3"])
                    conn.executescript("UPDATE tasks SET available_at=datetime('now','+1 hour') WHERE id='TASK-3';")
                    self.assertEqual([r["id"] for r in service.queue()], ["TASK-1"])
                    conn.executescript("UPDATE leases SET state='active';")
                    self.assertEqual(service.queue(), [])
                    conn.executescript("""
                        UPDATE leases SET state='released';
                        INSERT INTO lease_reservations VALUES ('TASK-1','pending',datetime('now','+1 hour'));
                    """)
                    self.assertEqual(service.queue(), [])
