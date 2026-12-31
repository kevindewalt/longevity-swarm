"""Radical simplicity and individual agency. Only disposable, fictional contacts."""
from contextlib import closing
from http.client import HTTPConnection
import json
import re
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import service
import landing


class Landing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        server = service.SiteServer(("127.0.0.1", 0), service.Gateway)
        self.port = server.server_port
        self.origin = f"http://127.0.0.1:{self.port}"
        settings = patch.multiple(service, DATA=self.directory, ORIGIN=self.origin)
        settings.start()
        self.addCleanup(settings.stop)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def request(self, path, body=None, **headers):
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            if body is None:
                conn.request("GET", path, headers=headers)
            else:
                headers.setdefault("Origin",self.origin)
                headers["Content-Type"] = "application/json"
                conn.request("POST", path, json.dumps(body), headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()

    def test_landing_page(self):
        home = self.request("/")[2].decode()
        self.assertEqual(home, self.request("/index.html")[2].decode())
        # Principle 2. Keep the service mark beside the wordmark only.
        header = home.split("<header>", 1)[1].split("</header>", 1)[0]
        self.assertIn('Longevity Swarm<span class="service-mark">℠</span>', header)
        self.assertEqual(home.count("℠"), 1)
        self.assertIn('href="#join">Get early access', home)
        self.assertIn('href="https://lifespan.io/">Lifespan Research Institute</a>', home)
        self.assertIn('playsinline controls preload="none"', home)
        for text in ("sample", "Sound on", "Ⅱ", "<dialog", "autoplay", "Watch the film"):
            self.assertNotIn(text, home)
        self.assertNotIn('id="motion"', home)
        self.assertNotIn("Pause animation", home)
        motion = self.request("/landing-motion.js")[2].decode()
        self.assertNotIn("#motion", motion)
        self.assertIn("prefers-reduced-motion", motion)
        self.assertIn("film-playing", motion)
        self.assertIn('id="copy"',self.request("/participate")[2].decode())
        self.assertEqual(self.request("/film.vtt")[1].get_content_type(),"text/vtt")
        self.assertEqual(self.request("/candle.jpg")[1].get_content_type(),"image/jpeg")
        movie = service.BASE / "www" / "and-many-more.mp4"
        for rg in ["0-1", "-2", "8-"]:
            status, headers, body = self.request("/and-many-more.mp4",Range="bytes="+rg)
            self.assertEqual(status,206)
            self.assertEqual(headers.get_content_type(),"video/mp4")
            self.assertIn("/"+str(movie.stat().st_size),headers["Content-Range"])
            data = movie.read_bytes()
            self.assertEqual(body, {"0-1":data[:2],"-2":data[-2:],"8-":data[8:]}[rg])
        self.assertEqual(self.request("/and-many-more.mp4", Range="bytes=999999999-")[0],416)

    def test_hls_and_independent_film(self):
        home = self.request("/")[2].decode()
        self.assertLess(home.index('<source src="/candles/film.m3u8"'), home.index('<source src="/and-many-more.mp4"'))
        self.assertNotIn("blob:",self.request("/")[1]["Content-Security-Policy"])
        self.assertIn('/film.js',home)
        self.assertIn('/landing.js',home)
        status, headers, playlist = self.request("/candles/film.m3u8")
        self.assertEqual((status,headers.get_content_type()),(200,"application/vnd.apple.mpegurl"))
        lines = playlist.decode().splitlines()
        self.assertEqual(lines[-1],"#EXT-X-ENDLIST")
        self.assertEqual(sum(float(l[8:-1]) for l in lines if l.startswith("#EXTINF:")),20)
        for name in (line for line in lines if line.endswith(".ts")):
            status, headers, data = self.request("/candles/"+name)
            self.assertEqual((status,headers.get_content_type()),(200,"video/mp2t"))
            self.assertEqual(data[0],0x47)
            self.assertEqual(len(data)%188,0)
        for i in range(20):
            status, headers, data = self.request(f"/candles/frames/{i:02}.webp")
            self.assertEqual((status,headers.get_content_type(),data[8:12]),(200,"image/webp",b"WEBP"))
        status, headers, data = self.request("/candles/sound.wav")
        self.assertEqual((status,headers.get_content_type(),data[8:12]),(200,"audio/wav",b"WAVE"))

    def test_terms_and_privacy(self):
        target = "https://mcp.longevityswarm.com/terms"
        status, headers, body = self.request("/terms", Host="longevityswarm.com")
        self.assertEqual((status, headers["Location"], body), (302, target, b""))
        home = self.request("/")[2].decode()
        footer = home.split("<footer", 1)[1].split("</footer>")[0]
        self.assertIn(target + '">Terms of Service', footer)
        self.assertNotIn("mcp.longevityswarm.com/research",footer)
        # Principles 2 and 6. Keep the explanation inline and the signup focused.
        self.assertEqual(re.findall(r'href="([^"]+)"', footer), ["https://lifespan.io/", "/media", target,
                         "/security", "/data-model", "https://github.com/kevindewalt/longevity-swarm"])
        self.assertNotIn("<a ", home.split('<section id="join"', 1)[1].split('</section>', 1)[0])
        self.assertIn("How the Swarm works", home)
        self.assertIn(target, self.request("/participate")[2].decode())
        self.assertEqual(self.request("/protocol.txt")[1]["Location"],
                         "https://mcp.longevityswarm.com/swarm-protocol.txt")
        self.assertNotIn(target + "#privacy", home)

    def test_press_kit(self):
        # Principles 2 and 6. Press downloads work without signup or a research page.
        from io import BytesIO
        from zipfile import ZipFile

        status, headers, page = self.request("/media")
        self.assertEqual((status, headers.get_content_type()), (200, "text/html"))
        self.assertEqual(page, self.request("/media/")[2])
        self.assertIn(b'href="mailto:media@lifespan.io"', page)
        self.assertNotIn(b"<form", page)
        self.assertNotIn(b"mcp.longevityswarm.com/research", page)
        links = re.findall(r'<a [^>]*download[^>]*href="([^"]+)"', page.decode())
        self.assertIn("/media/longevity-swarm-media-kit.zip", links)
        self.assertIn("/media/swarm-style-guide.pdf", links)
        types = {".ico": "image/x-icon", ".zip": "application/zip", ".png": "image/png",
                 ".pdf": "application/pdf", ".svg": "image/svg+xml"}
        files = {}
        for link in links + ["/icon.svg", "/apple-touch-icon.png"]:
            status, headers, data = self.request(link)
            self.assertEqual((status, headers.get_content_type()), (200, types[Path(link).suffix]), link)
            files[Path(link).name] = data
        with ZipFile(BytesIO(files.pop("longevity-swarm-media-kit.zip"))) as kit:
            self.assertIsNone(kit.testzip())
            packed = {Path(name).name: kit.read(name) for name in kit.namelist()}
            usage = packed["Brand-use.txt"].strip()
            self.assertIn(usage, page)
            self.assertIn(b"sponsors", usage)
            self.assertIn(b"criticism", usage)
            self.assertIn(b"SIL Open Font License", packed["Inter-LICENSE.txt"])
            for name, data in files.items():
                self.assertEqual(packed[name], data)
            for color in ("on-light", "on-dark", "black", "white"):
                for design in ("mark", "logo"):
                    base = f"swarm-{design}-{color}"
                    self.assertIn(b"<ellipse", packed[base + ".svg"])
                    self.assertNotIn(b"<text", packed[base + ".svg"])
                    self.assertTrue(packed[base + ".png"].startswith(b"\x89PNG"))

    def test_public_copy(self):
        # Principles 3, 4 and 9. No website detour or account for independent readers.
        for path in ("/swarm-protocol.txt", "/swarm-v1.zip", "/credits-v1.json", "/data.json"):
            status, headers, body = self.request(path, Host="longevityswarm.com")
            self.assertEqual((status, headers["Location"], body),
                             (302, "https://mcp.longevityswarm.com" + path, b""))
            self.assertNotIn(path.encode(), self.request("/")[2])

    def test_public_guide_for_both_apps(self):
        status, headers, body = self.request("/how-it-works.txt", Host="longevityswarm.com")
        self.assertEqual((status, headers["Location"], body),
                         (302, "https://mcp.longevityswarm.com/how-it-works.txt", b""))
        for path in ("/", "/about", "/how-it-works"):
            page = self.request(path)[2].decode()
            self.assertNotIn("how-it-works.txt",page)
            self.assertNotIn('href="/participate"',page)
        for path in ("/start","/start/","/start?code=ignored"):
            status, headers, body = self.request(path)
            self.assertEqual((status,headers['Location'],body),(302,"https://mcp.longevityswarm.com/start",b""))
        page = self.request("/how-it-works")[2].decode()
        self.assertNotIn("GitHub", page.split("<footer", 1)[0])
        self.assertIn("Connect ChatGPT or Claude", page)
        self.assertNotIn("Public posting currently requires", page)

    def test_join_routes_to_the_swarm(self):
        for path in ("/join", "/join/", "/join?next=elsewhere"):
            status, headers, body = self.request(path, Host="longevityswarm.com")
            self.assertEqual((status, headers["Location"], body),
                             (302, "https://mcp.longevityswarm.com/welcome", b""))

    def test_https_policy_for_public_domain(self):
        key = "Strict-Transport-Security"
        for path in ("/", "/join", "/and-many-more.mp4", "/missing"):
            headers = self.request(path, Host="longevityswarm.com", Range="bytes=0-1")[1]
            self.assertEqual(headers.get_all(key), ["max-age=31536000"])
        self.assertEqual(self.request("/api/early-access", {}, Host="LongevitySwarm.com:443")[1][key],
                         "max-age=31536000")
        self.assertNotIn(key, self.request("/")[1])
        self.assertNotIn(key, self.request("/", Host="lri-research-commons.onrender.com")[1])

    def test_public_domain_only_extends_interest_collection(self):
        url = "/api/early-access"
        app = "https://lri-research-commons.onrender.com"
        site = "https://longevityswarm.com"
        with patch.object(service, "ORIGIN", app):
            for other in ("http://longevityswarm.com", "https://longevityswarm.com.example.org",
                          "https://www.longevityswarm.com", "null", ""):
                self.assertEqual(self.request(url, {"email":"invalid@example.com"}, Origin=other)[0],400)
            self.assertEqual(self.request("/api/refresh", {}, Origin=site)[0],400)
            self.assertFalse((self.directory/"early-access").exists())
            for i, origin in enumerate((site, app)):
                status, _, response = self.request(url, {"email":f"user{i}@example.com"}, Origin=origin)
                self.assertEqual(status,200)
                receipt = json.loads(response)["receipt"]
                self.assertEqual(self.request(url, {"receipt":receipt, "roles":["researcher"]}, Origin=origin)[0],200)
            with closing(landing.database(self.directory)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM requests WHERE roles='researcher'").fetchone()[0],2)

    def test_expired_edit_code_clears_without_changing_interests(self):
        import landing, time
        from contextlib import closing
        with tempfile.TemporaryDirectory() as directory:
            with closing(landing.database(Path(directory))) as db, db:
                db.execute("INSERT INTO requests VALUES('test@example.invalid',?,'company','old')",
                           (int(time.time())-3601,))
            with closing(landing.database(Path(directory))) as db:
                self.assertEqual(db.execute("SELECT roles,receipt FROM requests").fetchone(), ("company", None))

    def test_interest_is_private_and_optional(self):
        url = "/api/early-access"
        email = "test@example.com"
        for bad in [{"email":"invalid"}, {"email":email,"roles":[]}, {"email":"x"*2000}]:
            self.assertEqual(self.request(url,bad)[0],400)
        self.assertEqual(self.request(url,{"email":email},Origin="https://example.com")[0],400)
        with patch.object(landing,"allow",return_value=False):
            self.assertEqual(self.request(url,{"email":email})[0],429)
        with patch.object(landing,"database",side_effect=sqlite3.OperationalError()):
            self.assertEqual(self.request(url,{"email":email})[0],503)
        self.assertFalse((self.directory/"early-access").exists())
        def post(**data):
            status, _, raw = self.request(url,data)
            self.assertEqual(status,200)
            self.assertNotIn(email.encode(),raw)
            self.assertTrue(json.loads(raw)["ok"])
            return json.loads(raw).get("receipt")
        receipt = post(email=email)
        repeat = post(email=email.upper())
        self.assertNotEqual(receipt,repeat)
        self.assertEqual(len(receipt),len(repeat))
        def check(roles):
            with closing(landing.database(self.directory)) as db:
                self.assertEqual(db.execute("SELECT email,roles FROM requests").fetchall(),[(email,roles)])
        check("")
        post(roles=["investor"],receipt=repeat)
        check("")
        self.assertEqual(self.request(url,{"roles":["bad"],"receipt":receipt})[0],400)
        post(roles=["researcher","company"],receipt=receipt)
        post(roles=["investor"],receipt=receipt)
        check("company,researcher")
        for path in [url,"/early-access/requests.sqlite","/requests.sqlite"]:
            self.assertEqual(self.request(path)[0],404)

    def test_new_http_signup_queues_once_and_never_waits_for_mail(self):
        import os
        import notify
        with patch.dict(os.environ, {"EARLY_ACCESS_CONFIRM": "yes", "EARLY_ACCESS_VERIFIED": "yes",
                                    "EARLY_ACCESS_RESEND_KEY": "fixture",
                                    "EARLY_ACCESS_REPLY_TO": "reply@example.org"}, clear=True), \
                patch.object(notify, "deliver", return_value="receipt") as provider:
            url = "/api/early-access"
            email = "Web@example.org"
            result = self.request(url, {"email": email})
            self.assertEqual(result[0], 200)
            self.assertEqual(self.request(url, {"email": email.upper()})[0], 200)
            self.assertEqual(self.request(url, {"receipt": json.loads(result[2])["receipt"],
                                               "roles": ["researcher"]})[0], 200)
            provider.assert_not_called()
            self.assertEqual(notify.process_one(self.directory), "accepted")
            self.assertEqual(notify.process_one(self.directory), "empty")
            provider.assert_called_once()
            self.assertEqual(provider.call_args.args[0]["to"], [email])
            self.assertEqual(self.request("/early-access/notices.sqlite")[0], 404)
