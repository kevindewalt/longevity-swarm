"""Two independent MCP clients on a disposable loopback host. Uses no cloud login."""

import asyncio
import base64
import hashlib
import json
import secrets
import socket
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit

import httpx
import uvicorn
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from connector.review import sign
from connector.seed import DOI, seed
from connector.service import make_app
from swarm.commons import bundle

CALLBACKS = {
    "chatgpt": "https://chatgpt.com/connector/oauth/connector_test_01",
    "claude": "https://claude.ai/api/mcp/auth_callback",
}


class Harness(unittest.TestCase):
    tools = {"read_swarm", "preview_note", "check_receipt"}
    storage = None

    @classmethod
    def setUpClass(cls):
        cls.key = Ed25519PrivateKey.generate()
        cls.start(0)

    @classmethod
    def start(cls, port):
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        cls.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        app = make_app(
            cls.url, base64.b64encode(cls.key.public_key().public_bytes_raw()), storage=cls.storage
        )
        cls.server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        cls.thread = threading.Thread(target=cls.server.run, kwargs={"sockets": [sock]}, daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started:
                break
            time.sleep(0.03)
        assert cls.server.started
        cls.client = httpx.Client(base_url=cls.url, follow_redirects=False, trust_env=False)

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.server.should_exit = True
        cls.thread.join(4)
        assert not cls.thread.is_alive()

    def op(self, action="status", who=None, reference=None, status=200):
        raw, sig = sign(self.key, self.url, action=action, who=who, reference=reference)
        result = self.client.post("/operator", content=raw, headers={"X-Trial-Signature": sig})
        self.assertEqual(result.status_code, status, result.text[:220])
        return result.json()

    def connect(self, who):
        callback = CALLBACKS[who]
        r = self.client.post(
            "/register",
            json={
                "client_name": "Trial",
                "redirect_uris": [callback],
                "token_endpoint_auth_method": "none",
                "scope": "trial",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
            },
        )
        self.assertEqual(r.status_code, 201, r.text[:170])
        cid = r.json()["client_id"]
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        )
        start = {"client_id": cid, "redirect_uri": callback, "resource": self.url + "/mcp"}
        r = self.client.get(
            "/authorize",
            params=dict(
                start,
                response_type="code",
                scope="trial",
                state="verify",
                code_challenge_method="S256",
                code_challenge=challenge,
            ),
        )
        self.assertIn(r.status_code, [302, 303], r.text[:150])
        link = r.headers["location"]
        self.assertTrue(link.startswith(self.url + "/pair/"), link.split("?")[0])
        ticket = urlsplit(link).path.split("/")[-1]
        confirmation = self.client.get(link)
        self.assertIn(ticket[:10], confirmation.text)
        self.assertEqual(confirmation.headers["referrer-policy"], "same-origin")
        self.assertEqual(self.client.post(link, headers={"Origin": self.url}).status_code, 403)
        self.op("pair", "claude" if who == "chatgpt" else "chatgpt", ticket, 409)
        self.op("pair", who, ticket)
        self.assertEqual(
            self.client.post(link, headers={"Origin": "https://example.org"}).status_code, 403
        )
        dest = self.client.post(link, headers={"Origin": self.url}).headers["location"]
        self.assertTrue(dest.startswith(callback + "?"))
        params = parse_qs(urlsplit(dest).query)
        self.assertEqual(params["state"], ["verify"])
        data = dict(
            start, code=params["code"][0], code_verifier=verifier, grant_type="authorization_code"
        )
        r = self.client.post("/token", data=data)
        self.assertEqual(r.status_code, 200, r.text[:120])
        self.assertGreaterEqual(self.client.post("/token", data=data).status_code, 400)
        return r.json()["access_token"]

    def ask(self, token, tool="read_swarm", args=None, error=False):
        async def fresh():
            async with (
                httpx.AsyncClient(headers={"Authorization": "Bearer " + token}, trust_env=False) as http,
                streamable_http_client(self.url + "/mcp", http_client=http) as (reader, writer, _),
                ClientSession(reader, writer) as session,
            ):
                await session.initialize()
                listed = await session.list_tools()
                self.assertEqual(
                    {t.name for t in listed.tools},
                    self.tools,
                )
                result = await session.call_tool(tool, args or {})
                self.assertEqual(result.isError, error, result.content[0].text[:140])
                return None if error else json.loads(result.content[0].text)

        return asyncio.run(fresh())


class Host(Harness):
    def test_access(self):
        self.assertEqual(self.client.get("/health").text, "ready")
        self.assertEqual(self.client.get("/notes.json").json(), seed())
        self.assertIn(seed()["edition"], self.client.get("/start").text)
        self.assertEqual(
            self.client.get("/.well-known/oauth-protected-resource/mcp").json()["resource"],
            self.url + "/mcp",
        )
        self.assertEqual(
            self.client.get("/.well-known/oauth-authorization-server").json()["issuer"].rstrip("/"),
            self.url,
        )
        self.assertEqual(self.client.post("/operator", json={"action": "approve"}).status_code, 403)
        self.assertEqual(self.client.get("/mcp").status_code, 401)
        self.assertEqual(
            self.client.post("/mcp", headers={"Authorization": "Bearer bad"}).status_code, 401
        )
        r = self.client.post(
            "/register", json={"client_name": "Other", "redirect_uris": ["https://example.org/other"]}
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get("/start", headers={"Host": "invalid.example"}).status_code, 400)
        signed, sig = sign(self.key, self.url, action="status")
        for expected in (200, 403):
            self.assertEqual(
                self.client.post(
                    "/operator", content=signed, headers={"X-Trial-Signature": sig}
                ).status_code,
                expected,
            )
        self.assertEqual(
            self.client.post(
                "/operator", content=signed + b" ", headers={"X-Trial-Signature": sig}
            ).status_code,
            403,
        )

    def test_exchange(self):
        a = self.connect("claude")
        b = self.connect("chatgpt")
        before = self.ask(a)
        self.assertEqual(self.ask(b)["edition"], before["edition"])
        sources = [k for k, n in before["notes"].items() if DOI in n.get("text", "")]
        draft = {
            "edition": before["edition"],
            "text": "Two publications?",
            "source_id": sources[0][:12],
            "parents": [{"id": k[:12], "relation": "uses"} for k in sources],
            "where": "Page 3, DOI",
        }

        def propose(token, d):
            return self.ask(token, "preview_note", d)["proposal"]

        propose(a, draft)
        self.assertEqual(self.ask(b)["edition"], before["edition"])
        first_review = self.op()["pending"]["claude"]["review"]
        self.op("refuse", "claude", first_review)
        self.assertFalse(self.ask(a, "check_receipt")["receipts"][0]["visible"])
        self.op("approve", "claude", first_review, 409)
        propose(a, draft)
        old = self.op()["pending"]["claude"]
        new = propose(
            a, dict(draft, text="The announcement lists the same DOI as the article. Count one study.")
        )
        new_review = self.op()["pending"]["claude"]["review"]
        self.op("approve", "claude", old["review"], 409)
        self.op("approve", "chatgpt", new_review, 409)
        pending = self.op()["pending"]["claude"]
        self.assertEqual(
            {k: pending[k] for k in ("note", "edition", "audience", "destination", "id", "expires")}, new
        )
        self.assertEqual(pending["id"], new["id"])
        self.assertNotIn("review", new)
        receipt = self.op("approve", "claude", new_review)
        self.assertEqual(receipt, self.op("approve", "claude", new_review))
        self.assertTrue(self.ask(a, "check_receipt")["receipts"][0]["visible"])
        result = self.ask(b)
        self.assertEqual(result["notes"][new["id"]], new["note"])
        self.assertEqual(result["your_notes_and_direct_replies"], {})
        self.assertEqual(len(result["notes"]), len(before["notes"]) + 1)
        self.ask(b, "preview_note", draft, error=True)
        correction = dict(
            draft,
            edition=result["edition"],
            text="The shared DOI proves the publication link, not an independent replication.",
            parents=[{"id": new["id"], "relation": "challenges"}, *draft["parents"]],
        )
        edit = propose(b, correction)
        self.op("approve", "chatgpt", self.op()["pending"]["chatgpt"]["review"])
        latest = self.ask(a)
        self.assertEqual(latest["your_notes_and_direct_replies"][new["id"]], {edit["id"]: "challenges"})
        self.assertEqual(latest["newest_first"][:2], [edit["id"], new["id"]])
        self.assertEqual(latest["edition"], bundle(latest["notes"].values())["edition"])
        self.assertEqual(self.ask(a), latest)
        self.assertEqual(self.ask(b)["notes"], latest["notes"])
        self.assertEqual(self.client.get("/notes.json").json(), seed())
        self.assertNotIn(new["id"], self.client.get("/start").text)
        self.op("disconnect", "chatgpt")
        self.assertEqual(
            self.client.get("/mcp", headers={"Authorization": "Bearer " + b}).status_code, 401
        )
