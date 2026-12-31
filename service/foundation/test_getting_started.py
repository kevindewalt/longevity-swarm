"""Exercise the post-connection handoff without contacting a real mailbox."""
import base64
import secrets
from html import escape
import tempfile
import unittest
from pathlib import Path
from queue import Queue
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.testclient import TestClient

from foundation import test_beta, views
from foundation.auth import Access
from foundation.domains import COLLECTION, PUBLIC
from foundation.getting_started import APPS, guide, help_text, starter
from foundation.server import build
from foundation.store import Store


class Handoff(unittest.TestCase):
    register_app = test_beta.BetaHarness.register_app
    login = test_beta.BetaHarness.login
    post = test_beta.BetaHarness.post
    url = PUBLIC

    def test_one_starter_with_early_model_advice(self):
        # Principles 2, 5 and 6. One shared prompt works even when the guide is unavailable.
        from foundation.invitations import render_invitation
        prompt = starter(PUBLIC)
        self.assertTrue(prompt.endswith(PUBLIC + "/start"))
        for cue in ("cure aging", "successful Swarm read", "only my app’s steps", "chatgpt.com/plugins",
                    "plain code block, never as a link", "same account", "return and say Done",
                    "Add custom MCP server", "replace /start with the site root", "OAuth", "Create as a plugin",
                    "link to /connect/claude", "Never ask for the code in chat"):
            self.assertIn(cue, prompt)
        self.assertNotIn(PUBLIC + "/mcp", prompt)
        tip = "If you have a choice, use the best thinking model available to you."
        invitation = render_invitation(PUBLIC)
        for surface in (invitation["html"], invitation["text"], views.welcome(PUBLIC, True).body.decode()):
            self.assertEqual(surface.count(tip), 1)
            self.assertLess(surface.index(tip), surface.index(prompt))
            self.assertNotIn(tip, prompt)

    def test_claude_setup(self):
        # Principles 2, 3, 5 and 6. No plugin search or manual entry on the main path.
        from foundation.server import public_guide
        link = ("https://claude.ai/customize/connectors?modal=add-custom-connector"
                "&connectorName=Longevity%20Swarm&connectorUrl=https%3A%2F%2Fmcp.longevityswarm.com")
        page = views.welcome(PUBLIC, True, "claude").body.decode()
        self.assertIn(f'href="{escape(link)}" target="_blank"', page)
        main = page.split("</details>")[1]
        self.assertNotIn("Copy the MCP", main)
        self.assertNotIn("Add → Add custom connector", main)
        self.assertIn("Confirm and add", main)
        self.assertIn(PUBLIC + "/connect/claude", help_text(PUBLIC))
        opening = public_guide(PUBLIC, "").split("Other apps,", 1)[0]
        claude = opening.split("Claude:", 1)[1]
        self.assertIn(f"]({PUBLIC}/connect/claude)", claude)
        self.assertNotIn("chatgpt.com", claude)
        self.assertNotIn("claude.ai/plugins", claude)
        self.assertIn("Connect Claude", claude)
        self.assertIn("Automatic registration", help_text(PUBLIC))
        self.assertIn("Connect Claude", page)
        step = page.split('id="ask">4. Get started</h2>')[1].split("<details>")[0]
        self.assertIn("return to that chat", step)
        self.assertNotIn("Open Claude ↗", step)
        self.assertNotIn("select", step.split("<article>")[0].lower())
        for part in guide("claude").iter_parts():
            email = part.get_content()
            self.assertIn("Otherwise, paste this prompt into a new chat in Claude.", email)
            for surface in (page, email):
                self.assertNotIn("in your chat tools", surface)
                self.assertNotIn("Primary is now connected", surface)
                self.assertNotIn("+ → Plugins → Connectors", surface)
        self.assertIn("+ → Plugins → Connectors", help_text(PUBLIC))
        self.assertIn("The Server URL is " + PUBLIC + "\n", help_text(PUBLIC))
        self.assertNotIn(PUBLIC + "/mcp", help_text(PUBLIC))
        self.assertNotIn("Advanced settings → Connectors", page)
        self.assertNotIn("Create as a plugin", page.replace(starter(PUBLIC), ""))
        self.assertNotIn("connector-name", views.welcome(PUBLIC, True, "chatgpt").body.decode())

    def test_tab_and_email_match(self):
        for app, (label, url) in APPS.items():
            html = views.welcome(PUBLIC, True, app).body.decode()
            self.assertIn("<title>Longevity Swarm</title>", html)
            self.assertIn('id="ask">4. Get started', html)
            self.assertNotIn('href="' + url + '"', html)
            self.assertEqual(html.count(starter(PUBLIC)), 1)
            self.assertIn(starter(PUBLIC), html)
            consent = views.connection_confirmation(label, "Example", email_verified=True).body.decode()
            self.assertLess(consent.index("return to that chat"), consent.index("Step 4"))
            self.assertIn("browser tab titled <b>Longevity Swarm</b>", consent)
            self.assertLess(consent.index("Step 4 — Get started"), consent.index("<button"))
            self.assertEqual("Primary is now connected" in consent, label == "ChatGPT")
            message = guide(app)
            self.assertEqual(message["Subject"], "Getting started with the Longevity Swarm")
            for part in message.iter_parts():
                body = part.get_content()
                self.assertNotIn("Step 4", body)
                self.assertNotIn("/welcome", body)
                self.assertIn(f"Otherwise, paste this prompt into a new chat in {label}.", body)
                self.assertIn("Next time, you can ask your AI directly", body)
                self.assertIn(starter(PUBLIC), body)
                self.assertEqual(body.count(starter(PUBLIC)), 1)
                self.assertNotIn("/help.txt", body)
                self.assertIn(PUBLIC + "/terms", body)
                self.assertIn("CC BY 4.0", consent)
                self.assertLess(body.index("return to that chat"), body.index(starter(PUBLIC)))
                self.assertNotIn(url, body)
                self.assertNotIn("onrender", body)

    def test_one_guide_per_app_after_verified_grant(self):
        inbox, guides = {}, Queue()
        email = "first@example.test"
        def send(to, msg):
            guides.put((to, msg))
            if "Claude" in msg.get_body().get_content():
                raise TimeoutError

        def access(store, ttl):
            obj = Access(store, ttl)
            obj.send_guide = send
            return obj

        with tempfile.TemporaryDirectory() as tmp, patch("foundation.server.Access", access):
            dsn, material = Path(tmp) / "db", secrets.token_urlsafe(36)
            key = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
            store = Store(COLLECTION, dsn, material)
            app = build(COLLECTION, base64.b64encode(key), dsn, material,
                        deliver=lambda to, label, code: inbox.update({label: code}))
            with TestClient(app, base_url=PUBLIC, follow_redirects=False) as client:
                self.client = client
                for slug in ("chatgpt", "chatgpt", "claude"):
                    label = APPS[slug][0]
                    with store.tx() as db:
                        for i in db.all("cooldown"):
                            db.drop("cooldown", i)
                        previous = any(k.startswith("guide/" + slug + "/") for k in db.all("joined"))

                    def verify(link):
                        self.post(link, {"step":"send", "email":email})
                        consent = self.post(link, {"step":"verify", "code":inbox.pop(label)})
                        self.assertIn("Step 4 — Get started", consent.text)
                        self.assertTrue(guides.empty())

                    _, auth = self.login(slug, admission=verify)
                    self.assertIn("access_token", auth)
                    if not previous:
                        to, msg = guides.get(timeout=3)
                        self.assertEqual(to, email)
                        self.assertIn(label, msg.get_body().get_content())
                    self.assertTrue(guides.empty())
                with store.tx() as db:
                    self.assertEqual(sum(k.startswith("guide/") for k in db.all("joined")), 2)
