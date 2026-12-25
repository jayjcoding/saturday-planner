"""MCP server: use the Saturday Planner from Claude (Desktop/Code) or any MCP client.

Three ways to run it:

    python mcp_server.py                          # stdio, for a local client (no auth needed)
    python mcp_server.py --http                   # streamable HTTP on http://127.0.0.1:8765/mcp, bearer-token auth
    python mcp_server.py --http --public-url URL  # hosted: binds 0.0.0.0:$PORT and serves URL/mcp

On Render the public URL comes from RENDER_EXTERNAL_URL on its own (see Dockerfile.mcp and render.yaml).

HTTP mode uses *demo* auth: static bearer tokens from MCP_DEMO_TOKENS
("token:client_name,token2:other"), default "demo-saturday-token:demo". It's there to show the
shape of an authenticated MCP endpoint (401 without a token, rate limits per client and overall);
for real use, swap DemoTokenVerifier for an OAuth/JWT verifier.
"""
from __future__ import annotations

import argparse
import functools
import hmac
import json
import os
import threading
import time
from collections import deque
from datetime import date, datetime, timezone
from urllib.parse import urlparse

import anyio
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError as MCPToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse

from agent.config import load_settings
from agent.geo import next_saturday
from agent.loop import new_conversation, run_agent
from agent.tools import REGISTRY, ToolContext, ToolError

HOST, PORT = "127.0.0.1", 8765
DEMO_TOKEN = "demo-saturday-token"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, ""))
    except ValueError:
        return default


# (calls, window seconds). A plan costs LLM tokens; a lookup only hits the free data APIs.
RATES = {"plan": (_env_int("MCP_PLANS_PER_HOUR", 10), 3600), "lookup": (_env_int("MCP_LOOKUPS_PER_HOUR", 60), 3600)}
GLOBAL_PLANS = (_env_int("MCP_GLOBAL_PLANS_PER_HOUR", 60), 3600)  # across every client: caps the LLM bill
MAX_CONCURRENT_PLANS = _env_int("MCP_MAX_CONCURRENT_PLANS", 3)    # a free instance has little CPU and memory


# ----------------------------- demo auth -----------------------------

def _demo_tokens() -> dict[str, str]:
    raw = os.environ.get("MCP_DEMO_TOKENS") or f"{DEMO_TOKEN}:demo"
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


# ----------------------------- limits -----------------------------

_calls: dict[tuple[str, str], deque] = {}
_lock = threading.Lock()
_plan_slots = threading.BoundedSemaphore(MAX_CONCURRENT_PLANS)


def _window(key: tuple[str, str], limit: int, window: int, what: str, now: float) -> deque:
    q = _calls.setdefault(key, deque())
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        raise ToolError(f"Rate limit: {what}. Try again in {int(window - (now - q[0])) + 1}s.")
    return q


def _check_rate(client: str, kind: str = "plan") -> None:
    """Count one call for `client`; plans also count against the server-wide cap. Raises ToolError when over."""
    n, window = RATES[kind]
    now = time.time()
    with _lock:
        mine = _window((kind, client), n, window, f"{n} {kind}s an hour per client", now)
        if kind == "plan":
            gn, gw = GLOBAL_PLANS
            _window(("plan", "*"), gn, gw, f"this demo server allows {gn} plans an hour in total", now).append(now)
        mine.append(now)


def _client_id() -> str:
    try:
        from mcp.server.auth.middleware.auth_context import get_access_token
        tok = get_access_token()
        return tok.client_id if tok else "local"
    except Exception:
        return "local"


_last_plans: dict[str, dict] = {}


def _remember(client: str, request: dict, plan: dict) -> None:
    _last_plans.pop(client, None)
    _last_plans[client] = {"saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "request": request, "plan": plan}
    while len(_last_plans) > 200:
        _last_plans.pop(next(iter(_last_plans)))


def _plain_errors(fn):
    """Our ToolErrors (rate limit, busy, unknown city) are meant for the user: pass their text to the client.
    The SDK hides the text of any other exception, so without this the client only sees 'Error executing tool'."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except ToolError as e:
            raise MCPToolError(str(e)) from e
    return wrapper


# ----------------------------- server -----------------------------

def build_server(http: bool = False, port: int = PORT, public_url: str | None = None) -> MCPServer:
    base = (public_url or f"http://{HOST}:{port}").rstrip("/")
    endpoint = f"{base}/mcp"
    tokens = _demo_tokens()
    kw = {}
    if http:
        kw = dict(
            token_verifier=DemoTokenVerifier(tokens, endpoint),
            auth=AuthSettings(issuer_url=base, resource_server_url=endpoint,
                              required_scopes=["plan"], validate_token_resource=True),
        )
    mcp = MCPServer(
        name="saturday-planner",
        instructions=("Plans a realistic Saturday in an Indian city from real data (OpenStreetMap, Open-Meteo or "
                      "MET Norway, OSRM, web events). Call plan_saturday with the user's preferences; if it returns "
                      "a question, ask the user and call again with the answer in `notes`. A plan takes 20-60s."),
        **kw,
    )

    @mcp.tool(description="Plan a full Saturday: timed stops, why each fits, costs, travel, trade-offs and a Plan B. "
                          "Takes 20-60s. May instead return one clarifying question when the input is vague. "
                          "`budget` is per person in INR; say 'total' in notes if it's for the whole group.")
    @_plain_errors
    async def plan_saturday(city: str, budget: int = 2000, available_time: str = "4 hours", mood: str = "",
                            interests: list[str] | None = None, constraints: list[str] | None = None,
                            notes: str = "", saturday: str | None = None, ctx: Context = None) -> dict:
        client = _client_id()
        if not _plan_slots.acquire(blocking=False):
            raise ToolError("The planner is busy with other requests right now. Try again in a minute.")
        try:
            _check_rate(client, "plan")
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
            step = 0

            def emit(e: dict) -> None:
                nonlocal step
                if e["type"] in ("tool_end", "warn", "recovered"):
                    line = f"{e.get('name') or 'note'}: {e.get('summary') or e.get('text') or ''}"[:200]
                    trace.append(line)
                elif e["type"] == "tool_start":
                    line = f"running {e.get('name')}…"
                else:
                    return
                if ctx is not None:  # live progress for clients that ask for it; never let it break the plan
                    step += 1
                    try:
                        anyio.from_thread.run(ctx.report_progress, step, None, line)
                    except Exception:
                        pass

            out = await anyio.to_thread.run_sync(lambda: run_agent(settings, tctx, msgs, emit))
        finally:
            _plan_slots.release()
        if out["type"] == "plan":
            _remember(client, prefs | {"notes": notes}, out["plan"])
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
    @_plain_errors
    async def saturday_weather(city: str) -> dict:
        _check_rate(_client_id(), "lookup")

        def run():
            tctx = _with_prefs(city, [], [])
            return REGISTRY["get_weather"](tctx, {"city": city})["result"]
        return await anyio.to_thread.run_sync(run)

    @mcp.tool(description="Real places from OpenStreetMap for a city: activities matching interests and food spots "
                          "(veg-aware), with opening hours, rough cost and crowd level.")
    @_plain_errors
    async def find_places(city: str, interests: list[str] | None = None, constraints: list[str] | None = None,
                          budget: int = 2000) -> dict:
        _check_rate(_client_id(), "lookup")

        def run():
            tctx = _with_prefs(city, interests, constraints, budget)
            acts = REGISTRY["get_activity_options"](tctx, {"interests": interests})["result"]
            food = REGISTRY["get_food_options"](tctx, {"max_cost_per_person": budget})["result"]
            return {"activities": acts.get("places", []), "food": food.get("places", [])}
        return await anyio.to_thread.run_sync(run)

    @mcp.prompt(name="plan_my_saturday", title="Plan my Saturday",
                description="Start a Saturday plan: asks for anything missing, then calls plan_saturday and "
                            "presents the itinerary.")
    def plan_my_saturday(city: str, who: str = "just me", vibe: str = "relaxed", budget: str = "",
                         time_window: str = "") -> str:
        known = [f"City: {city}.", f"Who: {who}.", f"Vibe: {vibe}."]
        if budget:
            known.append(f"Budget: {budget}.")
        if time_window:
            known.append(f"Free: {time_window}.")
        return ("Help me plan this Saturday. " + " ".join(known) + "\n"
                "If my budget, free hours or interests are missing, ask me for them in one short message first. "
                "Then call the plan_saturday tool. Present the result as a timed itinerary: each stop with why it "
                "fits me, the total cost against my budget, travel between stops, the trade-offs and the Plan B. "
                "End with anything the plan says to check before going.")

    @mcp.resource("planner://last-plan", name="last_plan", title="Your last plan", mime_type="application/json",
                  description="The most recent plan this server made for you (per client), as JSON.")
    def last_plan() -> str:
        saved = _last_plans.get(_client_id())
        return json.dumps(saved or {"message": "No plan yet. Call plan_saturday first."}, ensure_ascii=False)

    @mcp.resource("planner://about", name="about", title="About this server", mime_type="text/markdown",
                  description="Data sources, models and the demo limits.")
    def about() -> str:
        (pn, _), (ln, _), (gn, _) = RATES["plan"], RATES["lookup"], GLOBAL_PLANS
        return ("# Saturday Planner MCP server\n\n"
                "- **Places:** OpenStreetMap (Nominatim + Overpass), opening hours checked against the day\n"
                "- **Weather:** Open-Meteo, MET Norway as backup; air quality from Open-Meteo\n"
                "- **Travel:** OSRM road routes, Indian auto/metro fare tables\n"
                "- **Events:** Tavily web search, when a key is set\n"
                "- **Model:** DeepSeek V4.1 Flash, falling back to Groq and OpenRouter\n"
                "- **Checks:** every plan passes a 16-point validator (budget, hours, travel, time window) "
                "before it's returned\n\n"
                f"**Limits:** {pn} plans and {ln} lookups an hour per client, {gn} plans an hour in total, "
                f"{MAX_CONCURRENT_PLANS} plans at once.\n")

    if http:
        hint = DEMO_TOKEN if DEMO_TOKEN in tokens else "<your token>"

        @mcp.custom_route("/health", methods=["GET"])
        async def health(_: Request) -> JSONResponse:
            return JSONResponse({"status": "ok"})

        @mcp.custom_route("/", methods=["GET"])
        async def home(_: Request) -> PlainTextResponse:
            return PlainTextResponse(
                "Saturday Planner: MCP server\n\n"
                f"Endpoint:  {endpoint}\n"
                f"Auth:      Authorization: Bearer {hint}\n\n"
                "Add it to Claude Code:\n"
                f"  claude mcp add --transport http saturday-planner {endpoint} "
                f'--header "Authorization: Bearer {hint}"\n\n'
                "Tools:     plan_saturday, saturday_weather, find_places\n"
                "Prompt:    plan_my_saturday\n"
                "Resources: planner://last-plan, planner://about\n")

    return mcp


def host_check(public_url: str) -> TransportSecuritySettings:
    """Accept requests addressed to the public host (and localhost for health checks); refuse any other Host."""
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[urlparse(public_url).netloc, "127.0.0.1:*", "localhost:*"],
        allowed_origins=[public_url, "http://127.0.0.1:*", "http://localhost:*"],
    )


def run_http(port: int, public_url: str | None) -> None:
    """Serve streamable HTTP. With a public URL, bind every interface and accept that host name only."""
    public = (public_url or "").rstrip("/") or None
    # Stateless: no server-side session to lose when a free instance sleeps or restarts.
    build_server(http=True, port=port, public_url=public).run(
        "streamable-http", host="0.0.0.0" if public else HOST, port=port, stateless_http=True,
        transport_security=host_check(public) if public else None)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--http", action="store_true", help="serve streamable HTTP with demo bearer auth")
    ap.add_argument("--port", type=int, default=_env_int("PORT", PORT))
    ap.add_argument("--public-url", default=os.environ.get("MCP_PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL"),
                    help="the URL clients use (e.g. https://x.onrender.com); binds 0.0.0.0 when set")
    a = ap.parse_args()
    if a.http:
        run_http(a.port, a.public_url)
    else:
        build_server().run()


if __name__ == "__main__":
    main()
