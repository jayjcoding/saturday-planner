"""MCP server: demo auth, rate limit, and tools over an in-process client (offline)."""
from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("mcp")

import mcp_server  # noqa: E402
from mcp import Client  # noqa: E402

from agent.tools import ToolError  # noqa: E402


def test_demo_tokens_parse(monkeypatch):
    monkeypatch.setenv("MCP_DEMO_TOKENS", "abc:alice, def:bob")
    assert mcp_server._demo_tokens() == {"abc": "alice", "def": "bob"}
    monkeypatch.delenv("MCP_DEMO_TOKENS")
    assert mcp_server._demo_tokens() == {"demo-saturday-token": "demo"}


def test_verifier_accepts_known_and_rejects_unknown():
    v = mcp_server.DemoTokenVerifier({"good": "alice"}, "http://127.0.0.1:8765/mcp")
    tok = asyncio.run(v.verify_token("good"))
    assert tok and tok.client_id == "alice" and tok.scopes == ["plan"] and tok.resource.endswith("/mcp")
    assert asyncio.run(v.verify_token("bad")) is None
    assert asyncio.run(v.verify_token("")) is None


def test_rate_limit_per_client(monkeypatch):
    monkeypatch.setattr(mcp_server, "RATE", (2, 3600))
    mcp_server._calls.clear()
    mcp_server._check_rate("a")
    mcp_server._check_rate("a")
    with pytest.raises(ToolError):
        mcp_server._check_rate("a")
    mcp_server._check_rate("b")  # other clients unaffected


def test_tools_over_mcp(offline):
    async def run():
        async with Client(mcp_server.build_server()) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert names == {"plan_saturday", "saturday_weather", "find_places"}
            r = await c.call_tool("find_places", {"city": "Bangalore", "interests": ["walks"], "constraints": ["vegetarian"]})
            data = json.loads(r.content[0].text)
            assert data["activities"] and data["food"]
            bad = await c.call_tool("find_places", {"city": "Nowhereville"})
            assert bad.is_error
    asyncio.run(run())
