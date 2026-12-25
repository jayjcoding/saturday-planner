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
    monkeypatch.setattr(mcp_server, "RATES", {"plan": (2, 3600), "lookup": (1, 3600)})
    mcp_server._calls.clear()
    mcp_server._check_rate("a")
    mcp_server._check_rate("a")
    with pytest.raises(ToolError):
        mcp_server._check_rate("a")
    mcp_server._check_rate("b")  # other clients unaffected
    mcp_server._check_rate("a", "lookup")  # lookups have their own budget
    with pytest.raises(ToolError):
        mcp_server._check_rate("a", "lookup")


def test_global_plan_cap(monkeypatch):
    monkeypatch.setattr(mcp_server, "RATES", {"plan": (5, 3600), "lookup": (5, 3600)})
    monkeypatch.setattr(mcp_server, "GLOBAL_PLANS", (2, 3600))
    mcp_server._calls.clear()
    mcp_server._check_rate("a")
    mcp_server._check_rate("b")
    with pytest.raises(ToolError, match="in total"):
        mcp_server._check_rate("c")
    assert len(mcp_server._calls[("plan", "c")]) == 0  # a refused call isn't counted against the client


def test_busy_when_no_plan_slot(monkeypatch, offline):
    slots = mcp_server.threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(mcp_server, "_plan_slots", slots)

    async def run():
        async with Client(mcp_server.build_server()) as c:
            r = await c.call_tool("plan_saturday", {"city": "Bangalore"})
            assert r.is_error and "busy" in r.content[0].text
    asyncio.run(run())


def test_hosted_http_app():
    """Hosted mode: health and landing page are open, /mcp needs the token and the public Host."""
    from starlette.testclient import TestClient

    public = "https://mcp.example.com"
    app = mcp_server.build_server(http=True, public_url=public).streamable_http_app(
        stateless_http=True, transport_security=mcp_server.host_check(public), host="0.0.0.0")
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
    h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with TestClient(app, base_url=public) as c:
        assert c.get("/health").json() == {"status": "ok"}
        assert f"{public}/mcp" in c.get("/").text and "demo-saturday-token" in c.get("/").text
        assert c.post("/mcp", json=init, headers=h).status_code == 401
        assert c.post("/mcp", json=init, headers=h | {"Authorization": "Bearer nope"}).status_code == 401
        ok = c.post("/mcp", json=init, headers=h | {"Authorization": "Bearer demo-saturday-token"})
        assert ok.status_code == 200 and "saturday-planner" in ok.text
        evil = c.post("/mcp", json=init, headers=h | {"Authorization": "Bearer demo-saturday-token",
                                                       "Host": "evil.example.com"})
        assert evil.status_code == 421


def test_tools_over_mcp(offline):
    async def run():
        async with Client(mcp_server.build_server()) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert names == {"plan_saturday", "saturday_weather", "find_places"}
            assert [p.name for p in (await c.list_prompts()).prompts] == ["plan_my_saturday"]
            msg = (await c.get_prompt("plan_my_saturday", {"city": "Pune", "budget": "₹1500 each"})).messages[0]
            assert "Pune" in msg.content.text and "₹1500 each" in msg.content.text and "plan_saturday" in msg.content.text
            uris = {str(r.uri) for r in (await c.list_resources()).resources}
            assert uris == {"planner://last-plan", "planner://about"}
            last = json.loads((await c.read_resource("planner://last-plan")).contents[0].text)
            assert "No plan yet" in last["message"]
            r = await c.call_tool("find_places", {"city": "Bangalore", "interests": ["walks"], "constraints": ["vegetarian"]})
            data = json.loads(r.content[0].text)
            assert data["activities"] and data["food"]
            bad = await c.call_tool("find_places", {"city": "Nowhereville"})
            assert bad.is_error and "Couldn't find the city" in bad.content[0].text
    asyncio.run(run())
