"""The icon advertised on connection is public and does not require a session."""
import struct

import httpx

from foundation.test_beta import BetaHarness


class ServerIdentity(BetaHarness):
    def test_server_icon(self):
        _, grant = self.login("claude", "IconReader")
        response = self.client.post(
            "/mcp",
            headers={
                "Authorization": "Bearer " + grant["access_token"],
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0", "method": "initialize", "id": 1,
                "params": {
                    "protocolVersion": "2025-11-25", "capabilities": {},
                    "clientInfo": {"name": "Icon check", "version": "1"},
                },
            },
        )
        self.assertEqual(response.status_code, 200)
        info = response.json()["result"]["serverInfo"]
        src = self.url + "/swarm-icon.png"
        self.assertEqual(info["icons"], [
            {"src": src, "mimeType": "image/png", "sizes": ["512x512"]}
        ])
        icon = httpx.get(src, trust_env=False)
        self.assertEqual(icon.status_code, 200)
        self.assertEqual(icon.headers["content-type"], "image/png")
        self.assertEqual(icon.content[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", icon.content[16:24]), (512, 512))
        self.assertIn('href="/swarm-icon.png"', self.client.get("/welcome").text)
