# 🌤️ Perfect Saturday Planner

An AI agent that plans a realistic Saturday outing from your city, neighbourhood, budget, time window, mood, interests and constraints. It uses **real places**, **real weather and air quality**, and **real road routes**, explains why every stop fits you, and shows each step it took.

**Live app:** _add URL here_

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
- **Live agent trace**: every tool call with its arguments, result, timing and data source.

**Output**
- Timeline with numbered stops, travel legs, opening hours, veg and crowd badges, and Wikipedia blurbs and photos.
- Weather strip (morning to night), sunset time and air-quality index.
- Route map with the real road route, plus "Open in Google Maps".
- Export: 📅 calendar file (.ics), 📝 Markdown, 💬 WhatsApp share, copyable text.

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

## Run locally

```bash
make setup        # venv + deps
make secrets      # creates .streamlit/secrets.toml; paste your Groq key (free: console.groq.com/keys)
make run          # http://localhost:8501
make test         # 14 offline tests (no network, no LLM)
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
agent/geo.py        Geocoding, weather, HTTP clients with caching + rate limiting
tests/              Offline pytest suite (scripted fake LLM + network stubs)
```

## How I used AI tools

_Write your own 2–3 lines, for example: Planned the architecture and built the app with Claude Code; I chose the stack, free data sources and the validate-then-submit loop, and reviewed and tested each piece._
