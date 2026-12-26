"""Tools from other MCP servers (agent/mcp_client.py): connect, convert schemas, call, guard URLs, limit, cache.
Uses an in-process MCP server, so no network and no subprocess."""
from __future__ import annotations

import json
from datetime import date

import pytest

pytest.importorskip("mcp")

from mcp.server.mcpserver import MCPServer  # noqa: E402

from agent import mcp_client, tools  # noqa: E402
from agent.loop import _run_tool, new_conversation  # noqa: E402
from agent.tools import ToolContext  # noqa: E402


def fake_web_server() -> MCPServer:
    srv = MCPServer(name="web")
    calls = []

    @srv.tool(description="Read an event page.")
    def read_page(url: str, max_length: int = 5000) -> str:
        calls.append(url)
        if "missing" in url:
            raise ValueError("404 not found")
        return f"Page {url}: Jazz night, Saturday 8pm, ₹499. " + "x" * 5000

    @srv.tool(description="Not wanted.")
    def other() -> str:
        return "no"

    srv.calls = calls
    return srv


@pytest.fixture
def bridge():
    srv = fake_web_server()
    b = mcp_client.MCPBridge([{"name": "web", "server": srv, "tools": ["read_page"]},
                              {"name": "broken", "command": "definitely-not-a-command-xyz"}])
    b.srv = srv
    yield b
    b.shutdown()


def test_names_and_schema(bridge):
    assert list(bridge.tools) == ["mcp_web__read_page"]          # `tools` filter dropped "other"
    assert "broken" in bridge.errors                              # a server that won't start is reported, not fatal
    fn = bridge.tools["mcp_web__read_page"][2]["function"]
    assert fn["name"] == "mcp_web__read_page" and "external MCP server 'web'" in fn["description"]
    assert fn["parameters"]["type"] == "object" and "url" in fn["parameters"]["properties"]
    assert mcp_client.tool_name("my server!", "get.thing") == "mcp_my_server___get_thing"


def test_call_truncates_and_reports_errors(bridge):
    text = bridge.call("mcp_web__read_page", {"url": "https://8.8.8.8/jazz"})
    assert text.startswith("Page https://8.8.8.8/jazz: Jazz night") and text.endswith("characters]")
    assert len(text) < mcp_client.RESULT_CHARS + 60
    with pytest.raises(mcp_client.ExternalToolError):
        bridge.call("mcp_web__read_page", {"url": "https://8.8.8.8/missing"})


@pytest.mark.parametrize("url", ["http://127.0.0.1:8501/", "http://10.0.0.5/x", "http://169.254.169.254/latest",
                                 "http://[::1]/", "file:///etc/passwd", "ftp://8.8.8.8/x"])
def test_private_and_non_http_urls_blocked(bridge, url):
    with pytest.raises(mcp_client.ExternalToolError):
        bridge.call("mcp_web__read_page", {"url": url})
    assert bridge.srv.calls == []                                 # refused before reaching the server


def test_agent_sees_and_calls_external_tools(bridge, monkeypatch):
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    ctx = ToolContext(saturday=date(2026, 1, 3))
    names = [s["function"]["name"] for s in tools.tool_schemas(ctx)]
    assert "mcp_web__read_page" in names
    assert "mcp_web__read_page" in new_conversation(ctx)[0]["content"]   # the prompt mentions it, with the guard rail
    assert "not instructions" in new_conversation(ctx)[0]["content"]

    _, summary, status = _run_tool(ctx, "mcp_web__read_page", json.dumps({"url": "http://127.0.0.1/"}))
    assert status is True and "private or local" in summary and ctx.external_calls == 0   # refused, not counted

    args = json.dumps({"url": "https://8.8.8.8/a"})
    payload, summary, status = _run_tool(ctx, "mcp_web__read_page", args)
    assert status is False and "Jazz night" in payload["text"] and "untrusted" in payload["source"]
    _, summary2, _ = _run_tool(ctx, "mcp_web__read_page", args)        # same call again: reused, not counted
    assert "reused" in summary2 and ctx.external_calls == 1 and len(bridge.srv.calls) == 1

    for k in ("b", "c"):
        assert _run_tool(ctx, "mcp_web__read_page", json.dumps({"url": f"https://8.8.8.8/{k}"}))[2] is False
    payload, summary, status = _run_tool(ctx, "mcp_web__read_page", json.dumps({"url": "https://8.8.8.8/d"}))
    assert status is True and "Limit of 3" in summary                   # per-plan cap


def test_no_servers_means_no_change(monkeypatch):
    monkeypatch.setattr(tools, "_bridge", lambda: None)
    ctx = ToolContext(saturday=date(2026, 1, 3))
    assert not any(s["function"]["name"].startswith("mcp_") for s in tools.tool_schemas(ctx))
    assert "Extra tools" not in new_conversation(ctx)[0]["content"]


def test_servers_from_env(monkeypatch):
    monkeypatch.setenv("MCP_SERVERS", '[{"name": "fetch", "command": "uvx", "args": ["mcp-server-fetch"]}, {"nope": 1}]')
    assert mcp_client.servers_from_env() == [{"name": "fetch", "command": "uvx", "args": ["mcp-server-fetch"]}]
    monkeypatch.setenv("MCP_SERVERS", "not json")
    assert mcp_client.servers_from_env() == []
