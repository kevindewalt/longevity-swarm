"""Principles 2, 3, 5, 6 and 9. Use your own app without replacing another one."""
from unittest.mock import patch
from urllib.parse import urlsplit

from mcp.shared.auth import InvalidRedirectUriError
from pydantic import AnyUrl

from connector.test_service import CALLBACKS
from foundation import test_beta
from foundation.clients import RegisteredClient
from foundation.getting_started import guide, other_apps
from foundation.store import Store


class IndependentClients(test_beta.BetaHarness):
    inbox = test_beta.Invitation.inbox
    access_seconds = 3600
    deliver = staticmethod(test_beta.Invitation.deliver)
    message = test_beta.Invitation.message

    def test_registered_callbacks(self):
        examples = ["http://localhost:5511/oauth", "http://[::1]:4520/finish",
                    "http://127.0.0.1:5321/callback", "https://app.example.test/sign-in"]
        r = self.client.post("/register", json={"redirect_uris": examples, "token_endpoint_auth_method": "none"})
        self.assertEqual(r.status_code, 201)
        client = RegisteredClient.model_validate(r.json())
        for uri in examples + ["http://127.0.0.1:5546/callback"]:
            self.assertEqual(str(client.validate_redirect_uri(AnyUrl(uri))), uri)
        for uri in ["http://127.0.0.1:5546/different", "https://app.example.test:5555/sign-in",
                    "http://127.0.0.1:5546/callback?other=1", "https://other.example.test/sign-in"]:
            with self.assertRaises(InvalidRedirectUriError):
                client.validate_redirect_uri(AnyUrl(uri))
        for uri in ["http://app.example.test/callback", "https://u@app.example.test/callback",
                    "https://app.example.test/callback#fragment", "file:///tmp/return"]:
            result = self.client.post("/register", json={"redirect_uris": [uri]})
            self.assertEqual(result.status_code, 400)
            self.assertEqual(result.json()["error"], "invalid_redirect_uri")

    def test_independent_connections(self):
        email = "one-member@example.test"
        store = Store(self.url, self.dsn, self.material)
        local = "http://127.0.0.1:5577/callback"
        web = "https://unknown.example.test/return"
        def connect(name, uri):
            self.client.cookies.clear()
            with store.tx() as db:
                for k in db.all("cooldown"):
                    db.drop("cooldown", k)

            def signup(link):
                destination = urlsplit(uri).netloc
                self.assertIn(destination, self.client.get(link).text)
                self.assertEqual(self.post(link, {"step": "connect"}).status_code, 403)
                self.post(link, {"step": "send", "email": email})
                label, code = self.message(email)
                self.assertEqual(label, "this app")
                screen = self.post(link, {"step": "verify", "code": code}).text
                self.assertIn(destination, screen)
                self.assertIn("Connect this app", screen)
                self.assertIn("masked email and connected apps", screen)
                self.assertIn("disconnect every app", screen)
                self.assertNotIn("Step 4", screen)
                self.assertNotIn(email, screen)
            with patch.dict(CALLBACKS, {name: uri}):
                return self.login(name, admission=signup)

        a, first = connect("local", local)
        b, second = connect("another", local)
        c, third = connect("hosted", web)
        self.assertEqual(len({a,b,c}), 3)
        self.restart()
        names = set()
        for grant in (first, second, third):
            token = grant["access_token"]
            welcome = self.ask(token, "read_swarm", {"guide": "welcome"})
            self.assertIn("5. **Decide where to donate", welcome["operating_guide"])
            names.add(self.ask(token)["your_credit"])
        self.assertEqual(len(names), 1)
        self.assertEqual(self.client.post("/revoke", data=dict(client_id=a, client_secret="", token=first["access_token"])).status_code, 200)
        self.assertEqual(self.client.post("/mcp",headers={"Authorization":"Bearer "+first["access_token"]}).status_code,401)
        self.assertIn(self.ask(second["access_token"])["your_credit"],names)
        refresh = self.client.post("/token", data=dict(grant_type="refresh_token",client_id=c,
                                                        refresh_token=third["refresh_token"]))
        self.assertEqual(refresh.status_code,200)
        token = refresh.json()["access_token"]
        headers = {"Authorization":"Bearer "+token, "Accept":"application/json, text/event-stream"}
        for origin,status in [("https://unknown.example.test",200),("https://other.example.test",403)]:
            result = self.client.post("/mcp",headers=dict(headers,Origin=origin),
                                      json=dict(jsonrpc="2.0",id=1,method="tools/list"))
            self.assertEqual(result.status_code,status)
            if status == 200:
                self.assertIn("guide='questions' for current research questions", result.text)
                self.assertNotIn("privacy and public questions", result.text)
                self.assertIn("Swarm records and public sources", result.text)
                self.assertIn("private files", result.text)
        self.assertIn(self.ask(token)["your_credit"],names)

        # Two independently registered clients remain. The renewed grant must
        # be revoked too. Neither a name nor a secret is needed from the user.
        report = self.ask(token,"read_swarm",dict(guide="account"))
        self.assertEqual(report["email"], "o*****@exa*****.test")
        self.assertEqual({item["app"] for item in report["connections"]},
                         {"Local AI app","Other AI app (unknown.example.test)"})
        preview = self.ask(token,"disconnect_all_apps")
        self.assertFalse(preview["disconnected"])
        result = self.ask(token,"disconnect_all_apps",dict(confirmation=preview["confirmation"]))
        self.assertEqual(result["connections_ended"], 2)
        for access in (token,second["access_token"]):
            self.assertEqual(self.client.post("/mcp",headers={"Authorization":"Bearer "+access}).status_code,401)
        _, renewed = connect("hosted", web)
        new_token = renewed["access_token"]
        self.assertIn(self.ask(new_token)["your_credit"], names)
        self.ask(new_token,"disconnect_all_apps",dict(confirmation=preview["confirmation"]),error=True)

    def test_other_app_coaching(self):
        for path in ("/start", "/help.txt", "/how-it-works.txt"):
            text = self.client.get(path).text
            self.assertIn(other_apps(self.url), text)
            self.assertIn("dynamic client registration", text)
            self.assertIn("Connect this app", text)
        for part in guide("mcp-example").iter_parts():
            self.assertIn("your AI app",part.get_content())
            self.assertNotIn("mcp-example",part.get_content())
