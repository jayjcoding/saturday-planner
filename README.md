# 🌤️ Perfect Saturday Planner

An AI agent that plans a realistic Saturday outing from your city, neighbourhood, budget, time window, mood, interests and constraints. It uses **real places**, **real weather and air quality**, and **real road routes**, explains why every stop fits you, and shows each step it took.

**Live app:** https://saturday-planner-mlb5.onrender.com/ (free Render instance: the first visit after it has been idle takes ~30–50s to wake up)

**Code:** https://github.com/jayjcoding/saturday-planner · **Architecture:** [ARCHITECTURE.md](ARCHITECTURE.md)

```mermaid
flowchart LR
    U[User: form / free text / refine chat] --> A[Streamlit app]
    A -->|messages + tool schemas| L[LLM via OpenAI-compatible API<br/>DeepSeek V4.1 Flash → Groq → OpenRouter]
    L -->|tool calls| T{Tools}
    T --> P[parse_preferences]
    T --> W[get_weather<br/>Open-Meteo + AQI<br/>MET Norway backup]
    T --> S[get_activity / food_options<br/>OSM Overpass → Nominatim → curated]
    T --> E[search_events<br/>Tavily, optional]
    T --> C[estimate_cost + validate_plan<br/>deterministic rules]
    T --> Q[ask_clarifying_question]
    T --> F[submit_final_plan<br/>server re-validation + OSRM + Wikipedia]
    P & W & S & E & C --> L
    F --> A
    Q --> A
    A --> O[Timeline · map · budget · checklist · .ics / share link]
```

## Features

**Input, two ways**
- ✨ **Quick form**: city, neighbourhood, which Saturday, time-window slider, budget slider, people, solo/couple/friends/family, pace, mood chips, interest and constraint chips, travel mode (auto/cab, metro/bus, own vehicle, walk).
- 💬 **Describe it**: free text ("I'm in Pune near Koregaon Park, ₹1500, free after 3pm, quiet, coffee and books").
- 6 one-click presets, including failure cases (vague input, ₹150 budget, unknown city).

**The agent**
- Asks 1–2 clarifying questions with quick-reply buttons when the input is too vague.
- Calls tools to search places, food, weather and events, then estimates cost and validates the plan, iterating until it passes.
- Every stop has **"why it fits you"**, plus **trade-offs**, a **Plan B**, assumptions, and things to check.
- **Refine in chat**: "make it cheaper", "rain-proof it", "start at 5pm", "totally different plan". Every version is kept and you can switch between them.
- **Live agent trace**: every tool call with its arguments, result, timing and data source, plus LLM calls, tokens and the model used.
- **Multi-key, multi-provider fallback**: if a call is rate-limited, the key is rejected, the model is retired or the provider is down, the agent moves to the next route mid-run and carries on: each Groq key → smaller Groq models → OpenRouter free models → any other OpenAI-compatible provider. The trace shows each switch, and the sidebar shows the configured chain.
- **Built for free-tier limits** (Groq free: 8K tokens/minute and 100 requests/day *per model per key*):
  - instant failover instead of waiting out a 429;
  - rate-limited routes are remembered across runs, and the agent waits for a reset only when every route is busy (at most 25 s);
  - `max_tokens` is sized to fit the per-minute budget;
  - superseded drafts are trimmed from the history, and place data is kept compact;
  - weather, activity and food searches run as parallel calls in one step;
  - malformed tool calls are repaired from what the model wrote when possible, otherwise retried with a correction, then routed to another model.

**Output**
- Timeline with numbered stops, travel legs, opening hours, veg and crowd badges, and Wikipedia blurbs and photos.
- Weather strip (morning to night), sunset time and air-quality index.
- Route map with the real road route, plus "Open in Google Maps".
- 💸 Where the money goes (per stop and per ride) and % of budget used.
- 🎒 "What to carry", derived from forecast, air quality, stops, transport and group (umbrella, N95, photo ID for museums, mosquito repellent at dusk…).
- Export: 📅 calendar file (.ics), 📝 Markdown, 💬 WhatsApp share, 🔗 **shareable link** (the plan is compressed into the URL, no database needed), copyable text.

**Comfort**
- ❓ **Help** dialog in the app: how to use it, how to run it yourself (local, Docker, Streamlit Cloud), getting a free key, troubleshooting.
- ☀️ / 🌙 **Light and dark themes** with a one-click toggle in the sidebar. Your current plan survives the switch, and the map basemap follows the theme.

**Group planning**
- 👥 A Group tab: one row per person (budget, free hours, diet, interests, energy). The planner combines them without the LLM (lowest budget, the hours everyone is free, everyone's diet, the most tired person's pace; shows how before you plan) and the checker rejects any plan that leaves someone without a stop matching their interests. Each stop shows who it's for. Logic in `agent/group.py`.

**Also an MCP server**
- 🔌 Plan a Saturday straight from Claude Desktop / Claude Code via `mcp_server.py`: 3 tools, a prompt and 2 resources, run locally or hosted over HTTP with demo bearer-token auth. See [below](#use-it-from-claude-mcp-server).

**Made for a public demo**
- 🎲 *Surprise me* button.
- Identical requests within 30 min replay from cache, trace included, with no LLM tokens spent.
- Rate limits: 15 plans per visitor per hour, and 40 per 10 minutes across everyone on the server key. Bring-your-own-key users are exempt from the global limit.

## Integrations (all free)

| Integration | Used for | Key? |
|---|---|---|
| Groq (or any OpenAI-compatible LLM) | The agent | free key |
| OpenStreetMap: Overpass → Nominatim | Real places, opening hours, veg/diet tags, neighbourhood lookup | no |
| Open-Meteo | Geocoding, hourly forecast, sunrise/sunset, air quality | no |
| OSRM | Real road distances, times and route geometry | no |
| Wikipedia / Wikidata | Place blurbs and photos | no |
| Tavily | Live events on the day (optional tool, appears when a key is set) | free key, optional |
| Google Maps links | Directions for the whole route | no |

Visitors can also paste **their own key** in the sidebar (bring your own key), so the app works even if the server's free quota runs out.

## Tools the agent can call

| Tool | What it does |
|---|---|
| `parse_preferences` | Normalises budget ("2k"), time ("2pm-7pm", "after 3pm"), constraints, energy from mood, pace, transport; geocodes city and neighbourhood |
| `ask_clarifying_question` | Ends the turn with a question and options (max 2) |
| `get_weather` | Saturday forecast by time block, sunset, air quality |
| `get_activity_options` | Real places matched to interests (distance, Saturday hours, est. cost, crowd level) |
| `get_food_options` | Real cafés and restaurants; veg status from OSM tags |
| `search_events` | Web search for events that day (only with a Tavily key) |
| `estimate_cost` | Place costs × group + travel legs for the chosen transport mode |
| `validate_plan` | Time window, overlaps, travel time vs gaps, **Saturday opening hours**, budget, veg/crowd/alcohol rules, pace, rain, AQI |
| `submit_final_plan` | Re-validated on the server (bounced up to 2×), then enriched with road route, Wikipedia blurbs and map links |

The deterministic tools keep the model honest: it can only use place ids that a search returned, and a plan that breaks hard rules goes back to the model to fix.

## Failure handling

| Situation | Behaviour |
|---|---|
| Vague input / unknown city | Clarifying question with options |
| Old city names (Bangalore, Bombay, Madras…) | Alias map before geocoding |
| Overpass overloaded (common) | Circuit breaker → Nominatim → curated dataset (Bangalore, Mumbai, Delhi), labelled in the UI |
| Weather API down | Open-Meteo retried once, then MET Norway as backup; if both fail, the plan assumes fair weather with an indoor Plan B |
| Air quality / OSRM / Wikipedia down | Plan continues without them (heuristic travel times, no blurb) |
| Tiny budget | Mostly-free plan, said plainly |
| Plan breaks rules | Bounced to the model (max 2), then shown with warnings |
| Rate limit / bad key / missing model / malformed tool call | Switch key/model automatically; malformed calls are repaired or retried. Only if every route fails: friendly message + "Try again" |

## Evals

`make eval` (or `python -m evals.run_evals`) runs 7 scenarios against the **real** model and live data and checks properties of each result:

| Scenario | What's checked |
|---|---|
| `brief` (the assignment's example) | plan returned · every stop came from a search (no hallucinated venues) · "why it fits" on every item · inside the time window · within budget · no meat-focused or crowded places · ≤ 4 stops · mood parsed as low energy · trade-offs + Plan B |
| `vague` | asks a clarifying question with 2–4 options |
| `unknown_city` | asks a clarifying question with 2–4 options |
| `tiny_budget` (₹150, Mumbai) | plan basics · stays within the tiny budget · veg respected |
| `family_metro` (Delhi, 4 people) | plan basics · no bars · ≥ 2 stops · parsed transport = metro and group = 4 |
| `no_alcohol_nightlife` (Pune) | plan basics · no bars despite "nightlife" · within budget |
| `area_walk` (Indiranagar) | plan basics · within budget · walking parsed |

Results go to `evals/results.md`. Use `--model` to compare models, `--repeat 3` to measure consistency, and `--only brief vague` to run a subset.

## Run locally

```bash
make setup        # venv + deps
make secrets      # creates .streamlit/secrets.toml; paste your Groq key (free: console.groq.com/keys). A .env file works too (see .env.example)
make run          # http://localhost:8501
make test         # 77 offline tests (no network, no LLM)
make eval         # live evals against the real model (needs a key)
```

## Deploy (pick one)

**Streamlit Community Cloud (free, easiest)**
1. Push to GitHub. 2. share.streamlit.io → *Create app* → repo, branch `main`, file `app.py`.
3. *Advanced settings → Secrets*: paste `LLM_API_KEY = "gsk_…"` (and optionally `TAVILY_API_KEY`).

**Render (free, one click)**: *New → Blueprint* → pick the repo. `render.yaml` builds the Dockerfile and asks for the keys. It also describes the optional MCP service (see below).

**Hugging Face Spaces**: create a Space with the *Docker* SDK, push this repo, add `LLM_API_KEY` as a secret, and set `app_port: 8501` in the Space's README header.

**Any container host** (Railway, Fly.io, Cloud Run):
```bash
docker build -t saturday-planner .
docker run -p 8501:8501 -e LLM_API_KEY=gsk_... saturday-planner
```
The container honours `$PORT`.

## Use it from Claude (MCP server)

`mcp_server.py` exposes the planner as an [MCP](https://modelcontextprotocol.io) server, so Claude Desktop, Claude Code or any MCP client can plan a Saturday in chat. It reuses the same agent, tools and keys as the web app.

| MCP tool | What it does |
|---|---|
| `plan_saturday` | Full plan (stops, why each fits, costs, travel, trade-offs, Plan B) plus a short trace, with live progress; or one clarifying question to answer via `notes` |
| `saturday_weather` | Saturday weather and air quality for a city |
| `find_places` | Real OpenStreetMap activities and veg-aware food spots for a city |

Also a prompt, `plan_my_saturday` (fills in a planning request for you), and two resources: `planner://last-plan` (your last plan) and `planner://about` (data sources and limits).

**Hosted (no install).** Add the hosted endpoint to Claude Code:
```bash
claude mcp add --transport http saturday-planner https://<mcp-service>.onrender.com/mcp \
  --header "Authorization: Bearer demo-saturday-token"
```
Then ask Claude: *"Plan my Saturday in Pune, ₹1500 each for two, 3–9pm, books and coffee."* The free instance sleeps when idle: open the URL in a browser first to wake it (up to a minute).

**Local:**
```bash
pip install -r requirements-mcp.txt
python mcp_server.py                 # stdio, for a local client
python mcp_server.py --http          # http://127.0.0.1:8765/mcp with demo bearer auth
```

**Claude Code:** `claude mcp add saturday-planner -- /path/to/.venv/bin/python /path/to/mcp_server.py`

**Claude Desktop** (`claude_desktop_config.json`):
```json
{"mcpServers": {"saturday-planner": {"command": "/path/to/.venv/bin/python", "args": ["/path/to/mcp_server.py"]}}}
```

**Hosting it yourself.** `Dockerfile.mcp` runs `python mcp_server.py --http` on `$PORT`. On Render: New → Web Service → this repo → Dockerfile path `./Dockerfile.mcp`, health check path `/health`, and the same keys as the web app (`DEEPSEEK_API_KEY` and/or `LLM_API_KEY`). Render's `RENDER_EXTERNAL_URL` becomes the public URL; elsewhere set `MCP_PUBLIC_URL`. `render.yaml` describes both services.

**Demo auth (HTTP mode).** Requests need `Authorization: Bearer <token>`; anything else gets `401`. Tokens come from `MCP_DEMO_TOKENS` (`token:client,token2:client2`, default `demo-saturday-token:demo`). Limits: 10 plans and 60 lookups an hour per client, 60 plans an hour in total, 3 at once (`MCP_PLANS_PER_HOUR`, `MCP_LOOKUPS_PER_HOUR`, `MCP_GLOBAL_PLANS_PER_HOUR`, `MCP_MAX_CONCURRENT_PLANS`). Hosted mode only answers requests addressed to its public host name. This shows the shape of an authenticated MCP endpoint; for production, swap `DemoTokenVerifier` for a real OAuth/JWT verifier.

## Configuration

| Variable | Default |
|---|---|
| `DEEPSEEK_API_KEY` | — (optional, paid; when set, DeepSeek V4.1 Flash is the **primary** model and everything below becomes its fallback) |
| `DEEPSEEK_MODELS` | `deepseek-flash` (DeepSeek V4.1 Flash) |
| `LLM_PRIMARY` | `deepseek` when a DeepSeek key is set; `groq` keeps Groq first and DeepSeek second |
| `LLM_API_KEY` (or `GROQ_API_KEY`) | — |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` |
| `LLM_MODEL` | `openai/gpt-oss-120b` |
| `LLM_FALLBACK_MODELS` | `openai/gpt-oss-20b,qwen/qwen3.8-27b` (Groq only) |
| `LLM_API_KEY_2`, `LLM_API_KEY_3` … (or `LLM_API_KEYS=a,b,c`) | extra keys for the same provider. Use separate accounts: keys in one Groq account share its limits |
| `OPENROUTER_API_KEY` / `OPENROUTER_MODELS` | OpenRouter fallback, free `:free` tool-calling models by default |
| `FALLBACK_BASE_URL` / `FALLBACK_API_KEY` / `FALLBACK_MODEL` | any other OpenAI-compatible provider as the last resort |
| `TAVILY_API_KEY` | — (optional, enables live events) |
| `MCP_SERVERS` | — (prototype, optional) other MCP servers whose tools the agent can use, as JSON, e.g. `[{"name":"fetch","command":"uvx","args":["mcp-server-fetch"]}]` lets it open event pages and check the date. Also `{"name":…,"url":…,"headers":{…}}` for HTTP servers. Max 3 calls a plan; private/local URLs are refused |

To use OpenRouter instead, set `LLM_BASE_URL=https://openrouter.ai/api/v1` and pick any tool-calling model.

## Project layout

```
app.py              Streamlit app: input, run orchestration, trace, refine chat
ui/plan_view.py     Plan rendering: timeline, weather strip, metrics, map, exports
ui/exports.py       .ics / Markdown / WhatsApp
ui/styles.py        CSS
agent/loop.py       Agent loop: model ↔ tools, parallel tool execution, trace events
agent/tools.py      Tool schemas + implementations
agent/planning.py   Opening-hours parser, travel/cost maths, validation rules
agent/places.py     OSM categories, Overpass/Nominatim search, ranking, fallback data
agent/integrations.py  OSRM, Wikipedia, air quality, Tavily, Google Maps links
agent/checklist.py  "What to carry" rules
ui/share_link.py    Plan ⇄ compressed URL token (size-capped, validated)
evals/run_evals.py  Live scenario evals with property checks
agent/geo.py        Geocoding, weather, HTTP clients with caching + rate limiting
agent/group.py      Group planning: merge everyone's preferences, fairness check
agent/mcp_client.py Uses tools from other MCP servers (optional, MCP_SERVERS)
mcp_server.py       MCP server (stdio / HTTP, local or hosted, demo bearer auth) over the same agent
Dockerfile.mcp      Container for the hosted MCP server (second Render service)
tests/              Offline pytest suite (scripted fake LLM + network stubs)
```

## How I used AI tools

I built this with Claude Code as a pair programmer. I set the direction (stack, free real-data sources instead of mocks, the validate-then-submit loop, the free-tier fallback strategy) and Claude Code wrote most of the code to that spec.
I tested every step myself: offline pytest suite, live evals on 7 scenarios, and running real plans against Groq/OpenRouter. When live runs failed (rate limits, retired models, malformed tool calls), I used those failures to drive the fixes.
