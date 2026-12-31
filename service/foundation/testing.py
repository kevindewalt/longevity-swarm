"""Isolated local MCP clients for service tests."""
import asyncio
import json
import unittest

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from foundation.signing import sign

CALLBACKS = {
    "chatgpt": "https://chatgpt.com/connector/oauth/connector_test_01",
    "claude": "https://claude.ai/api/mcp/auth_callback",
}


class Harness(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.key = Ed25519PrivateKey.generate()
        cls.start(0)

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
