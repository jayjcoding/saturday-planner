# Perfect Saturday Planner — Build Plan (Streamlit edition)

Assignment: https://bitscale-ai.notion.site/AI-Engineer-Assignment-Perfect-Saturday-Planner-35a94448dee3811f9e8befd7b9d9cb78
Time box: ~2 hours. Simplicity + product thinking > polish.

## 1. Requirements checklist (from the brief)

| Requirement | How we meet it |
|---|---|
| Hosted UI, public URL | Streamlit Community Cloud (free) |
| Understand preferences (JSON or free text) | Form **and** chat box; `parse_preferences` tool normalises both |
| ≥3 tools, not one giant prompt | 8 tools, Claude drives them in a tool-use loop |
| Realistic, specific plan | Real places from OpenStreetMap, real weather, travel-time + cost + time validation |
| Explain why each part fits | `why_it_fits` field is required on every itinerary item |
| ≥1 failure case handled gracefully | Unknown city, budget too low, no matches, data API down, LLM error, validation never passes (§6) |
| Simple trace | Live `st.status` timeline of every tool call (args, result summary, duration, data source) |
| **Bonus** real data | OpenStreetMap Overpass (places) + Open-Meteo (geocoding + Saturday weather), free and keyless |
| **Bonus** streaming "thinking" trace | Trace steps render live as the loop runs |
| **Bonus** fallback plan | Curated fallback dataset + a "Plan B" (rain / low budget) in every result |
| **Bonus** clarifying questions | `ask_clarifying_question` tool ends the turn; the UI shows the question with quick-reply buttons |
| **Bonus** trade-offs | `tradeoffs[]` in the final plan |
| **Bonus** no unrealistic suggestions | `validate_plan` checks time, budget, travel distance, opening hours and constraints; the agent must revise on failure |

## 2. Stack & cost

- **Python 3.12, Streamlit, `openai` SDK, `httpx`.**
- **LLM: Groq free tier via the OpenAI SDK** (OpenAI-compatible). `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` come from secrets, so OpenRouter or any OpenAI-compatible provider is a config change.
  - Free-tier rate limits mean small tool payloads (compact place lists) and a friendly 429 message.
- **Manual tool loop** (not a framework): emits a trace step per tool call, stops early for clarifying questions, and enforces a hard turn cap.
- **Data:** Open-Meteo geocoding + forecast (no key), OSM via Overpass → Nominatim (no key; Overpass is often overloaded), plus `data/fallback/*.json` curated places for Bangalore, Mumbai and Delhi.

Total running cost: **$0** (Streamlit hosting, Groq free tier, keyless data APIs).

## 3. Architecture

```
Streamlit page (form / chat input)
   │  on submit
   ▼
run_agent(prefs_or_text, history, on_event)      # agent/loop.py
   loop (max 8 turns):
     client.messages.create(model, system, tools, messages)
     for each tool_use block (run concurrently via ThreadPoolExecutor):
        on_event("tool_start") → run tool → on_event("tool_end", summary, ms, source)
     append ALL tool_results in ONE user message
   stop on: submit_final_plan | ask_clarifying_question | max turns | error
   ▼
on_event writes into st.status(...) live → trace panel
final plan → itinerary cards; clarify → buttons that resubmit with the answer
```

The conversation lives in `st.session_state`, so a clarification answer continues the same run.

## 4. Tools

| # | Tool | Implementation | Notes |
|---|---|---|---|
| 1 | `parse_preferences(raw_text?, structured?)` | Deterministic: regex + vocab (₹/"2k" → 2000, "4 hours"/"afternoon" → minutes) | Returns normalised prefs + `missing_fields[]` + `vague` |
| 2 | `ask_clarifying_question(question, options[])` | **Terminal**: ends the turn; UI renders buttons | Max 2 per session |
| 3 | `get_weather(city)` | Open-Meteo geocode → next Saturday hourly forecast | Rain → indoor; heat → no midday walks |
| 4 | `get_activity_options(city, interests[], constraints[])` | Overpass, ~8 km radius; interest → OSM tags (walks → parks/gardens/lakes, music → `music_venue`/`live_music=yes`/bars, art → museum/gallery, books → `shop=books`, games → bowling/arcade) | Each place has lat/lon, `opening_hours` if tagged, `crowd_hint`, `source: osm or fallback` |
| 5 | `get_food_options(city, budget, constraints[])` | Overpass restaurant/cafe + `diet:vegetarian`, `cuisine` | OSM has no prices, so we use a price-band heuristic labelled "est." |
| 6 | `estimate_cost_and_travel(items[])` | Deterministic: item costs + haversine → travel minutes (~18 km/h) + auto/cab fare | Per-leg breakdown + totals |
| 7 | `validate_plan(plan, prefs)` | Deterministic: time ≤ available, cost ≤ budget (warn +10%, fail +25%), legs ≤ 40 min, open at that hour, veg-only, crowd vs "avoid crowds", weather fit | `{ok, issues[]}`; max 2 revisions |
| 8 | `submit_final_plan(plan)` | **Terminal**, strict schema (§5) | |

The system prompt tells the model to call weather, activities and food in parallel, and to pass `validate_plan` before `submit_final_plan`.

## 5. Final plan schema

```python
class Place(BaseModel): name; area; lat; lon; maps_url; source: Literal["osm","fallback"]
class Item(BaseModel):  start: str; end: str; kind: Literal["activity","food","travel"]
                        place: Place | None; description: str; why_it_fits: str; est_cost_inr: int
class Plan(BaseModel):  title; summary; timeline: list[Item]
                        totals: {cost_inr, duration_min, travel_min}
                        tradeoffs: list[str]; plan_b: {reason, swap}; warnings: list[str]
```

## 6. Failure handling (all visible in the trace)

1. **Unknown city**: geocode returns nothing, so the agent asks "Did you mean …?" or offers the fallback cities.
2. **Budget too low**: a plan of free activities, stated plainly.
3. **No matching places**: widen the radius, then the fallback dataset, then an honest generic plan with a note.
4. **Overpass/Open-Meteo timeout (8 s)**: fallback dataset, badged `fallback`.
5. **Validation never passes**: after 2 revisions, return the best plan with `warnings[]`.
6. **Vague input**: clarifying question (max 2).
7. **LLM error, refusal or max turns**: friendly `st.error` + "Try again"; the trace shows where it stopped. A missing API key shows a clear setup message.
8. **Abuse limits**: input ≤ 1,000 characters, ≤ 8 turns, `max_tokens` capped.

Sidebar demo presets: Happy path (Bangalore) · Vague input · ₹150 budget · Unknown city.

## 7. UI (single page)

- **Sidebar:** presets + "About / how it works".
- **Input:** tabs for **Form** (city, budget slider, hours, mood, interest + constraint multiselects) and **Chat** (`st.chat_input`).
- **Agent trace:** `st.status("Planning your Saturday…")` with one line per step ("🔧 get_food_options(Bangalore, ₹2000, veg) → 6 veg cafés · OSM · 1.2s"), collapsed when done.
- **Result:** itinerary cards (time, place, Maps link, cost, "Why this fits you"), totals vs budget/time as `st.metric`, trade-offs, Plan B, warnings. Optional `st.map` of the stops.
- **Clarification:** the question with option buttons and a free-text answer.

## 8. Repo layout

```
app.py                       # Streamlit UI
agent/
  loop.py                    # tool loop + event callback
  llm.py                     # Anthropic client (only provider-specific file)
  prompt.py                  # system prompt
  schemas.py                 # pydantic models + tool JSON schemas
  tools/ parse_prefs.py weather.py places.py cost_travel.py validate.py
  data/ overpass.py geocode.py price_bands.py
data/fallback/ bangalore.json mumbai.json delhi.json
requirements.txt
.streamlit/secrets.toml.example
README.md  PLAN.md
```

## 9. Build order (~2 h)

| Step | Time | Output |
|---|---|---|
| 1. Venv, `requirements.txt`, hello-world `app.py`, git init, push to GitHub, deploy on Streamlit Cloud, add `ANTHROPIC_API_KEY` secret | 10 min | Live URL early |
| 2. Schemas + deterministic tools (parse, cost/travel, validate) + fallback JSON | 25 min | Tools runnable from a script |
| 3. Real-data tools: geocode, weather, Overpass with timeout and fallback | 20 min | Live places for any city |
| 4. Agent loop + prompt + CLI test (`python -m agent.loop "…"`) | 20 min | Plans printed in the terminal |
| 5. Streamlit UI: input, live trace, plan cards, clarify flow, presets | 25 min | End to end locally |
| 6. Failure-case pass with presets; tune the prompt | 10 min | All presets behave |
| 7. Push and redeploy, smoke-test prod, README + AI-usage note, optional Loom | 10 min | Submission |

## 10. Deployment (Streamlit Community Cloud)

1. `gh repo create saturday-planner --public --source . --push` (Community Cloud needs a GitHub repo; private repos also work once you grant access).
2. share.streamlit.io → New app → pick the repo, branch `main`, file `app.py`.
3. Advanced settings → Secrets: `ANTHROPIC_API_KEY = "sk-ant-..."`. The code reads `st.secrets`, then the env var.
4. Wake the app just before submitting, since free apps sleep after ~12 h idle.
5. Send a generic `User-Agent` (e.g. `saturday-planner-demo`) to Overpass and Open-Meteo.

Fallback host if needed: Hugging Face Spaces (Streamlit SDK, also free).

## 11. Submission

1. Live Streamlit URL
2. GitHub repo
3. README: what it does, architecture, tools table, failure cases, local run (`pip install -r requirements.txt && streamlit run app.py`)
4. 2–3 lines on AI-tool usage
5. Loom < 2 min: happy path → vague input with clarification → low-budget fallback, pointing at the trace

## 12. Stretch

- Toggle for Haiku vs Sonnet in the sidebar (quality vs cost demo)
- Google Places for ratings and price levels, if a key is available
- "Regenerate this slot" button
