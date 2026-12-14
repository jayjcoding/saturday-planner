# 🌤️ Perfect Saturday Planner

An AI agent that plans a realistic Saturday outing from your city, neighbourhood, budget, time window, mood, interests and constraints. It uses **real places**, **real weather and air quality**, and **real road routes**, explains why every stop fits you, and shows each step it took.

**Live app:** _add URL here_

```mermaid
flowchart LR
    U[User: form / free text / refine chat] --> A[Streamlit app]
    A -->|messages + tool schemas| L[LLM via OpenAI-compatible API<br/>Groq → fallback models]
    L -->|tool calls| T{Tools}
    T --> P[parse_preferences]
    T --> W[get_weather<br/>Open-Meteo + AQI]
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
  - malformed tool calls are retried, then routed to another model.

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
| Weather / air quality / OSRM / Wikipedia down | Plan continues without them (heuristic travel times, no blurb) |
| Tiny budget | Mostly-free plan, said plainly |
| Plan breaks rules | Bounced to the model (max 2), then shown with warnings |
| Rate limit / bad key / missing model / malformed tool call | Friendly message + "Try again"; malformed calls are retried |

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
make test         # 27 offline tests (no network, no LLM)
make eval         # live evals against the real model (needs a key)
```

## Deploy (pick one)

**Streamlit Community Cloud (free, easiest)**
1. Push to GitHub. 2. share.streamlit.io → *Create app* → repo, branch `main`, file `app.py`.
3. *Advanced settings → Secrets*: paste `LLM_API_KEY = "gsk_…"` (and optionally `TAVILY_API_KEY`).

**Render (free, one click)**: *New → Blueprint* → pick the repo. `render.yaml` builds the Dockerfile and asks for the keys.

**Hugging Face Spaces**: create a Space with the *Docker* SDK, push this repo, add `LLM_API_KEY` as a secret, and set `app_port: 8501` in the Space's README header.

**Any container host** (Railway, Fly.io, Cloud Run):
```bash
docker build -t saturday-planner .
docker run -p 8501:8501 -e LLM_API_KEY=gsk_... saturday-planner
```
The container honours `$PORT`.

## Configuration

| Variable | Default |
|---|---|
| `LLM_API_KEY` (or `GROQ_API_KEY`) | — |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` |
| `LLM_MODEL` | `openai/gpt-oss-120b` |
| `LLM_FALLBACK_MODELS` | `openai/gpt-oss-20b,qwen/qwen3.8-27b` (Groq only) |
| `LLM_API_KEY_2`, `LLM_API_KEY_3` … (or `LLM_API_KEYS=a,b,c`) | extra keys for the same provider. Use separate accounts: keys in one Groq account share its limits |
| `OPENROUTER_API_KEY` / `OPENROUTER_MODELS` | OpenRouter fallback, free `:free` tool-calling models by default |
| `FALLBACK_BASE_URL` / `FALLBACK_API_KEY` / `FALLBACK_MODEL` | any other OpenAI-compatible provider as the last resort |
| `TAVILY_API_KEY` | — (optional, enables live events) |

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
tests/              Offline pytest suite (scripted fake LLM + network stubs)
```

## How I used AI tools

_Write your own 2–3 lines, for example: Planned the architecture and built the app with Claude Code; I chose the stack, free data sources and the validate-then-submit loop, and reviewed and tested each piece._
