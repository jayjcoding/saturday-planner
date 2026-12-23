"""MCP server: use the Saturday Planner from Claude (Desktop/Code) or any MCP client.

Two ways to run it:

    python mcp_server.py                 # stdio, for a local client (no auth needed)
    python mcp_server.py --http          # streamable HTTP on http://127.0.0.1:8765/mcp, bearer-token auth

HTTP mode uses *demo* auth: static bearer tokens from MCP_DEMO_TOKENS
("token:client_name,token2:other"), default "demo-saturday-token:demo". It's there to show the
shape of an authenticated MCP endpoint (401 without a token, per-client rate limit); for real use,
swap DemoTokenVerifier for an OAuth/JWT verifier.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import threading
import time
from collections import deque
from datetime import date

import anyio
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import Context, MCPServer

from agent.config import load_settings
from agent.geo import next_saturday
from agent.loop import new_conversation, run_agent
from agent.tools import REGISTRY, ToolContext, ToolError

HOST, PORT = "127.0.0.1", 8765
RATE = (10, 3600)  # plans per client per hour


# ----------------------------- demo auth -----------------------------

def _demo_tokens() -> dict[str, str]:
    raw = os.environ.get("MCP_DEMO_TOKENS") or "demo-saturday-token:demo"
    out = {}
    for part in raw.split(","):
        tok, _, name = part.strip().partition(":")
        if tok:
            out[tok] = name or "client"
    return out


class DemoTokenVerifier:
    """Accepts a fixed set of bearer tokens. Demo only: no expiry, no OAuth flow."""

    def __init__(self, tokens: dict[str, str], resource: str):
        self.tokens = tokens
        self.resource = resource

    async def verify_token(self, token: str) -> AccessToken | None:
        for known, client in self.tokens.items():
            if hmac.compare_digest(token, known):
                return AccessToken(token=token, client_id=client, scopes=["plan"],
                                   expires_at=int(time.time()) + 3600, resource=self.resource)
        return None


_calls: dict[str, deque] = {}
_lock = threading.Lock()


def _check_rate(client: str) -> None:
    n, window = RATE
    now = time.time()
    with _lock:
        q = _calls.setdefault(client, deque())
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= n:
            raise ToolError(f"Rate limit: {n} plans per hour for this client. Try again in {int(window - (now - q[0]))}s.")
        q.append(now)


def _client_id(ctx: Context | None) -> str:
    try:
        from mcp.server.auth.middleware.auth_context import get_access_token
        tok = get_access_token()
        return tok.client_id if tok else "local"
    except Exception:
        return "local"


# ----------------------------- server -----------------------------

def build_server(http: bool = False, port: int = PORT) -> MCPServer:
    kw = {}
    if http:
        resource = f"http://{HOST}:{port}/mcp"
        kw = dict(
            token_verifier=DemoTokenVerifier(_demo_tokens(), resource),
            auth=AuthSettings(issuer_url=f"http://{HOST}:{port}", resource_server_url=resource,
                              required_scopes=["plan"], validate_token_resource=True),
        )
    mcp = MCPServer(
        name="saturday-planner",
        instructions=("Plans a realistic Saturday in an Indian city from real data (OpenStreetMap, Open-Meteo, OSRM, "
                      "web events). Call plan_saturday with the user's preferences; if it returns a question, ask the "
                      "user and call again with the answer in `notes`."),
        **kw,
    )

    @mcp.tool(description="Plan a full Saturday: timed stops, why each fits, costs, travel, trade-offs and a Plan B. "
                          "Takes 30-90s. May instead return one clarifying question when the input is vague.")
    async def plan_saturday(city: str, budget: int = 2000, available_time: str = "4 hours", mood: str = "",
                            interests: list[str] | None = None, constraints: list[str] | None = None,
                            notes: str = "", saturday: str | None = None, ctx: Context = None) -> dict:
        _check_rate(_client_id(ctx))
        settings = load_settings()
        day = date.fromisoformat(saturday) if saturday else next_saturday()
        tctx = ToolContext(saturday=day)
        msgs = new_conversation(tctx)
        prefs = {"city": city, "budget": budget, "available_time": available_time, "mood": mood,
                 "interests": interests or [], "constraints": constraints or []}
        content = "Plan my Saturday. My preferences (JSON):\n" + json.dumps(prefs, ensure_ascii=False)
        if notes:
            content += f"\nExtra notes / answer to your question: {notes}"
        msgs.append({"role": "user", "content": content})

        trace: list[str] = []

        def emit(e: dict) -> None:
            if e["type"] in ("tool_end", "warn", "recovered"):
                trace.append(f"{e.get('name') or 'warn'}: {e.get('summary') or e.get('text') or ''}"[:200])

        out = await anyio.to_thread.run_sync(lambda: run_agent(settings, tctx, msgs, emit))
        if out["type"] == "plan":
            return {"type": "plan", "plan": out["plan"], "trace": trace, "model": out.get("route")}
        if out["type"] == "clarify":
            return {"type": "question", "question": out.get("question"), "options": out.get("options"), "trace": trace}
        return {"type": "error", "message": out.get("message"), "trace": trace}

    def _with_prefs(city: str, interests, constraints, budget: int = 2000) -> ToolContext:
        tctx = ToolContext(saturday=next_saturday())
        res = REGISTRY["parse_preferences"](tctx, {"city": city, "budget": budget, "interests": interests or [],
                                                    "constraints": constraints or []})
        if tctx.city_geo is None:
            raise ToolError(f"Couldn't find the city '{city}'. {res.get('summary', '')}")
        return tctx

    @mcp.tool(description="Saturday weather and air quality for a city (hourly rain chance, temperature, sunset).")
    async def saturday_weather(city: str) -> dict:
        def run():
            tctx = _with_prefs(city, [], [])
            return REGISTRY["get_weather"](tctx, {"city": city})["result"]
        return await anyio.to_thread.run_sync(run)

    @mcp.tool(description="Real places from OpenStreetMap for a city: activities matching interests and food spots "
                          "(veg-aware), with opening hours, rough cost and crowd level.")
    async def find_places(city: str, interests: list[str] | None = None, constraints: list[str] | None = None,
                          budget: int = 2000) -> dict:
        def run():
            tctx = _with_prefs(city, interests, constraints, budget)
            acts = REGISTRY["get_activity_options"](tctx, {"interests": interests})["result"]
            food = REGISTRY["get_food_options"](tctx, {"max_cost_per_person": budget})["result"]
            return {"activities": acts.get("places", []), "food": food.get("places", [])}
        return await anyio.to_thread.run_sync(run)

    return mcp


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--http", action="store_true", help="serve streamable HTTP with demo bearer auth")
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args()
    if a.http:
        build_server(http=True, port=a.port).run("streamable-http", host=HOST, port=a.port)
    else:
        build_server().run()


if __name__ == "__main__":
    main()
