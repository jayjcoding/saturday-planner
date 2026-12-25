"""Use tools from other MCP servers inside the planner (prototype).

MCP_SERVERS (a JSON list) says what to connect to:

    [{"name": "fetch", "command": "uvx", "args": ["mcp-server-fetch"]},
     {"name": "wx", "url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ..."}, "tools": ["forecast"]}]

`command`/`args` start a local server over stdio; `url` (+ optional `headers`) connects over streamable HTTP;
`tools` optionally keeps only some of a server's tools. Each tool becomes an agent tool named
`mcp_<server>__<tool>`, with the server's own JSON schema, and the model calls it like any built-in tool.

The MCP SDK is async and the agent loop is threaded, so one background thread runs an event loop that holds every
session open; tool calls hop onto it with run_coroutine_threadsafe. Each session lives inside its own task (anyio
needs a context manager to be entered and exited in the same task) and closes when shutdown() sets the stop event.
"""
from __future__ import annotations

import asyncio
import copy
import ipaddress
import json
import os
import re
import socket
import threading
from urllib.parse import urlparse

RESULT_CHARS = 3000      # cap on text handed back to the model (token budget; Groq allows ~8K tokens a minute)
CONNECT_TIMEOUT = 45     # first `uvx` run downloads the server
CALL_TIMEOUT = 40


class ExternalToolError(Exception):
    pass


def _safe_name(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", s)[:28]


def tool_name(server: str, tool: str) -> str:
    """OpenAI-style function names allow [a-zA-Z0-9_-], up to 64 chars."""
    return f"mcp_{_safe_name(server)}__{_safe_name(tool)}"[:64]


def openai_schema(name: str, server: str, tool) -> dict:
    raw = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
    params = copy.deepcopy(raw) or {"type": "object", "properties": {}}
    params.setdefault("type", "object")
    params.setdefault("properties", {})
    params.pop("$schema", None)
    params.pop("title", None)
    desc = f"[from the external MCP server '{server}'] {tool.description or tool.name}"
    return {"type": "function", "function": {"name": name, "description": desc[:900], "parameters": params}}


def check_url(url: str) -> None:
    """Refuse URLs that point at this machine or a private network (the model chooses the URL, and on a hosted
    server a fetch tool could otherwise reach internal addresses)."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ExternalToolError(f"Only public http(s) URLs are allowed, not '{url[:80]}'.")
    try:
        infos = socket.getaddrinfo(p.hostname, None)
    except socket.gaierror:
        raise ExternalToolError(f"Can't resolve '{p.hostname}'.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise ExternalToolError(f"'{p.hostname}' is a private or local address; not allowed.")


def _text(result) -> str:
    parts = []
    for block in result.content or []:
        if getattr(block, "type", "") == "text":
            parts.append(block.text)
        else:
            parts.append(f"[{getattr(block, 'type', 'content')} omitted]")
    if not parts and getattr(result, "structured_content", None):
        parts.append(json.dumps(result.structured_content, ensure_ascii=False))
    return "\n".join(parts).strip()


def _transport(spec: dict):
    from mcp import StdioServerParameters
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    if "server" in spec:              # an in-process MCPServer (tests)
        return spec["server"]
    if spec.get("url"):
        return streamable_http_client(spec["url"], http_client=create_mcp_http_client(headers=spec.get("headers") or {}))
    if spec.get("command"):
        env = {**os.environ, **(spec.get("env") or {})}
        return StdioServerParameters(command=spec["command"], args=list(spec.get("args") or []), env=env)
    raise ValueError("needs 'url' or 'command'")


class MCPBridge:
    def __init__(self, servers: list[dict]):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="mcp-bridge", daemon=True)
        self.thread.start()
        self.clients: dict[str, object] = {}
        self.tools: dict[str, tuple[str, str, dict]] = {}   # agent tool name -> (server, tool, schema)
        self.errors: dict[str, str] = {}
        self._stop = None
        self._tasks = []
        self._run(self._start(servers), CONNECT_TIMEOUT * max(1, len(servers)) + 5)

    def _run(self, coro, timeout: float):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    async def _start(self, servers: list[dict]) -> None:
        self._stop = asyncio.Event()
        readies = []
        for spec in servers:
            ready = self.loop.create_future()
            self._tasks.append(asyncio.create_task(self._hold(spec, ready)))
            readies.append((spec, ready))
        for spec, ready in readies:
            name = spec.get("name") or "server"
            try:
                client, tools = await asyncio.wait_for(ready, CONNECT_TIMEOUT)
            except BaseException as e:  # noqa: BLE001 (a server that won't start must not stop the planner)
                self.errors[name] = f"{type(e).__name__}: {e}"[:300]
                continue
            try:
                keep = set(spec.get("tools") or [])
                found = {}
                for t in tools:
                    if not keep or t.name in keep:
                        n = tool_name(name, t.name)
                        found[n] = (name, t.name, openai_schema(n, name, t))
            except Exception as e:  # odd schema: skip this server, keep the others
                self.errors[name] = f"bad tool list: {type(e).__name__}: {e}"[:300]
                continue
            self.clients[name] = client
            self.tools.update(found)

    async def _hold(self, spec: dict, ready: asyncio.Future) -> None:
        from mcp import Client

        try:
            async with Client(_transport(spec)) as client:
                tools = (await client.list_tools()).tools
                ready.set_result((client, tools))
                await self._stop.wait()
        except BaseException as e:  # noqa: BLE001
            if not ready.done():
                ready.set_exception(e)

    def schemas(self) -> list[dict]:
        return [schema for _, _, schema in self.tools.values()]

    def call(self, name: str, args: dict) -> str:
        server, tool, _ = self.tools[name]
        for key in ("url", "uri"):
            if isinstance(args.get(key), str):
                check_url(args[key])
        try:
            result = self._run(self.clients[server].call_tool(tool, args), CALL_TIMEOUT)
        except TimeoutError:
            raise ExternalToolError(f"{server}/{tool} took longer than {CALL_TIMEOUT}s")
        text = _text(result)
        if result.is_error:
            raise ExternalToolError(text[:400] or f"{server}/{tool} failed")
        if len(text) > RESULT_CHARS:
            text = text[:RESULT_CHARS] + f"\n[… cut at {RESULT_CHARS} characters]"
        return text

    def shutdown(self) -> None:
        if self._stop is not None:
            self.loop.call_soon_threadsafe(self._stop.set)
            try:
                self._run(asyncio.wait(self._tasks, timeout=10), 15) if self._tasks else None
            except Exception:
                pass
        self.loop.call_soon_threadsafe(self.loop.stop)


# ----------------------------- one bridge per process -----------------------------

_bridge: MCPBridge | None = None
_bridge_key: str | None = None
_lock = threading.Lock()


def servers_from_env() -> list[dict]:
    from agent.config import _get

    raw = _get("MCP_SERVERS")
    if not raw:
        return []
    try:
        servers = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return [s for s in servers if isinstance(s, dict) and s.get("name")]


def get_bridge(servers: list[dict] | None = None) -> MCPBridge | None:
    """The process-wide bridge for MCP_SERVERS (or `servers`), started on first use; None when nothing is set."""
    global _bridge, _bridge_key
    servers = servers_from_env() if servers is None else servers
    if not servers:
        return None
    key = json.dumps(servers, sort_keys=True, default=id)
    with _lock:
        if _bridge is None or _bridge_key != key:
            if _bridge is not None:
                _bridge.shutdown()
            _bridge, _bridge_key = MCPBridge(servers), key
        return _bridge


def reset_bridge() -> None:
    global _bridge, _bridge_key
    with _lock:
        if _bridge is not None:
            _bridge.shutdown()
        _bridge, _bridge_key = None, None
