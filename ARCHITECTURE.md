# Architecture

How the Perfect Saturday Planner works, from the click to the finished plan. File references are `path:line`.

## 1. The short version

The planner is a **tool-calling agent** written in plain Python, with no agent framework.

- An LLM decides *what to do next* ("look up the weather", "find veg food", "submit this plan").
- Python code *does* it: calls real APIs, does the maths, and checks the plan.
- A loop passes results back to the LLM until it either submits a plan that passes the checks or asks the user a question.

```mermaid
flowchart LR
    UI[Streamlit web app<br/>app.py] --> LOOP
    MCP[MCP server<br/>mcp_server.py] --> LOOP
    LOOP[Agent loop<br/>agent/loop.py] <-->|chat + tool schemas / tool calls| LLM[LLM<br/>DeepSeek → Groq → OpenRouter]
    LOOP -->|runs| TOOLS[9 tools<br/>agent/tools.py]
    TOOLS --> RULES[Plan rules<br/>agent/planning.py]
    TOOLS --> DATA[(Live data<br/>OSM · Open-Meteo · OSRM · Wikipedia · Tavily)]
    TOOLS --> FB[(Curated fallback<br/>data/fallback/*.json)]
```

## 2. Why there's no LangChain or LangGraph

LangChain and LangGraph are *convenience layers*. The ability that makes an agent possible, **tool calling** (also called function calling), is built into the LLM API itself:

1. You send the model the conversation **and** a list of tools, each described as a JSON schema (name, description, arguments).
2. Instead of text, the model can reply with `tool_calls`: "call `get_weather` with `{"city": "Bangalore"}`".
3. Your code runs that function and appends the result as a `{"role": "tool", ...}` message.
4. You call the model again. Repeat.

This is a `while` loop of about 150 lines (`agent/loop.py:232`). LangChain would wrap the same API calls; LangGraph would express the same loop as a graph. Writing it by hand gave this project:

- **Full control over failure handling:** per-error fallback across keys, models and providers (§6), which frameworks don't do this precisely.
- **A transparent trace:** every step is an event the UI streams, with no hidden prompts or retries.
- **Small token payloads:** results are trimmed and old drafts stubbed out to fit free-tier limits.
- **Fewer dependencies:** `openai` (the SDK, pointed at any compatible provider), `httpx`, `streamlit`, `pydantic`.

The trade-off: features like memory stores, built-in tracing and many integrations would need writing by hand. A single focused agent doesn't need them.

## 3. Components

| Layer | File | Responsibility |
|---|---|---|
| UI | `app.py`, `ui/*.py` | Form and free-text input, live trace, plan rendering, map, exports, share links, help, theme, rate limits, cache |
| MCP | `mcp_server.py`, `Dockerfile.mcp` | Exposes the same agent to Claude Desktop/Code: 3 tools, a prompt and 2 resources, over stdio or HTTP (local or hosted) with demo bearer auth |
| Agent loop | `agent/loop.py` | Model ↔ tools loop, parallel tool calls, trace events, fallback routing |
| Prompt | `agent/prompt.py` | The step-by-step workflow and hard rules for the model |
| Tools | `agent/tools.py` | 9 tools: schemas the model sees, plus Python implementations |
| Rules | `agent/planning.py` | Opening hours, travel time, cost, and all plan validation. No LLM. |
| Places | `agent/places.py` | OSM category mapping, Overpass/Nominatim search, ranking, cost/crowd heuristics, curated fallback |
| Geo / HTTP | `agent/geo.py` | Geocoding, weather, Overpass/Nominatim clients, 1-hour cache, Nominatim throttling |
| Integrations | `agent/integrations.py` | OSRM routes, Wikipedia/Wikidata, air quality, Tavily, Google Maps links |
| Config | `agent/config.py` | Reads keys from Streamlit secrets, env vars or `.env`; builds the ordered list of LLM routes |
| Tests | `tests/` | 78 offline tests: scripted fake LLM, stubbed network |
| Evals | `evals/run_evals.py` | 7 live scenarios against the real model, with property checks |

## 4. One request, step by step

```mermaid
sequenceDiagram
    participant U as User
    participant A as app.py
    participant L as loop.py
    participant M as LLM
    participant T as tools.py
    participant P as planning.py
    U->>A: Plan my Saturday (form → JSON)
    A->>A: rate limit + cache check
    A->>L: run_agent(settings, ctx, messages, emit)
    L->>M: system prompt + user JSON + tool schemas
    M-->>L: call parse_preferences
    L->>T: parse_preferences → city, budget, window, energy, constraints
    L->>M: result
    M-->>L: call get_weather + get_activity_options + get_food_options (+ search_events)
    L->>T: run all four in parallel (thread pool)
    L->>M: results
    M-->>L: call submit_final_plan(draft)
    L->>T: submit_final_plan
    T->>P: validate(draft)
    P-->>T: fails: "only 0 min between A and B, travel ~12 min"
    T-->>L: ToolError (plan rejected)
    L->>M: "Plan rejected… fix and resubmit"
    M-->>L: call submit_final_plan(fixed draft)
    T->>P: validate → ok
    T->>T: OSRM road times + Wikipedia + map links
    L-->>A: {"type": "plan", ...}
    A-->>U: timeline · why it fits · trade-offs · Plan B · map · costs
```

Every arrow inside the loop also emits a **trace event** (`tool_start`, `tool_end`, `llm`, `warn`), which `app.py` writes into the live trace box as it happens.

## 5. The agent loop (`agent/loop.py`)

- **Memory is the message list.** The system prompt, user message, each assistant tool request and each tool result are appended in order. Follow-ups ("make it cheaper") are appended to the same list, so the model still has the place IDs it found.
- **Step limit:** `MAX_TURNS = 12` (`:22`). A step lost to a provider error doesn't count (`turn -= 1`).
- **Order of tool execution** (`:285–320`):
  - `parse_preferences` runs first, alone, because other tools need the resolved city;
  - the other non-final tools run in parallel in a thread pool;
  - final tools run last, in order.
- **Final tools:** `submit_final_plan` and `ask_clarifying_question`. The run ends only when one of them succeeds. A rejected plan is an error result, so the loop continues.
- **Errors go back to the model:** `_run_tool` (`:194`) turns bad JSON, unknown tools, `ToolError` and crashes into `{"error": ...}` tool results. The model reads "weather service failed" and adapts; the app never crashes.
- **Token control:**
  - `_max_tokens` (`:53`) fits Groq's 8K tokens-per-minute limit;
  - `_shrink_old_drafts` (`:87`) stubs out earlier plan drafts;
  - `_compact` in tools trims each place to 11 fields;
  - after a plan is accepted, its stored result shrinks to a summary (`:458`).
- **No-tool replies:** if the model answers in prose, it's nudged to use the tools. If it does it again, the conversation is handed to another model before giving up.
- **Malformed tool calls** (Groq returns `400 tool_use_failed` when an open model writes a tool call in the wrong format), handled in three steps:
  1. **Repair:** Groq's error includes what the model actually wrote (`failed_generation`). `_salvage_calls` reads the usual broken formats (`<function=name>{...}</function>`, bare JSON `{"name", "arguments"}`, lists) and runs those calls. There's no extra LLM call, and only real tool names are accepted.
  2. **Retry with a correction:** if it can't be repaired, the same model is asked once more with a one-off hint ("use the standard function-calling format"). The hint is sent with that request only and never stored in the conversation.
  3. **Switch model:** after 2 failed retries the model is ruled out for this run and the next route takes over.
- **Lenient arguments:** `_parse_args` accepts code-fenced JSON, trailing commas and double-encoded JSON. `_norm_name` cleans names like `functions.get_weather` or `get_weather<|channel|>commentary`, and calls without an id get one.
- **Trace icons:** ✅ ok, 🔁 the checker sent the draft back (an expected revision, not a failure), ↻ a problem the agent handled itself (repair, retry, model switch), ⚠️ a real tool error.

## 6. LLM providers and fallback routing

**Providers.** Any OpenAI-compatible chat API works. This deployment uses:

| Provider | Models | Role |
|---|---|---|
| **DeepSeek** (`api.deepseek.com`) | `deepseek-flash` = DeepSeek V4.1 Flash | **Primary** whenever `DEEPSEEK_API_KEY` is set. Paid but cheap (about $0.15 / $0.60 per 1M input/output tokens off-peak), with no free-tier per-minute limits. Called with thinking **off** (`extra_body={"thinking": {"type": "disabled"}}`, `loop.py` `_extra_body`): in thinking mode with tools DeepSeek requires every earlier `reasoning_content` to be sent back, or it returns 400 |
| **Groq** (`api.groq.com/openai/v1`) | `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b` (free tier) | First fallback (primary if there's no DeepSeek key). Fast: about 1s per step |
| **OpenRouter** (`openrouter.ai/api/v1`) | `nvidia/nemotron-3-ultra-550b-a55b:free`, `meta/muse-ember-1.1:free`, `nvidia/nemotron-3.5-super-vl:free`, `z-ai/glm-5.3:free` | Backup: 20–60s per step |
| Generic | Any `FALLBACK_BASE_URL` + `FALLBACK_API_KEY` + `FALLBACK_MODEL` | Optional extra |

**Routes.** `agent/config.py` builds an ordered list of *routes* (key × provider × model):
1. each DeepSeek model, each DeepSeek key (`_with_deepseek`);
2. then for each Groq model, each Groq key;
3. then each OpenRouter model, each OpenRouter key.

`LLM_PRIMARY=groq` puts Groq first and DeepSeek second. A DeepSeek account out of credit returns `402`: that key is ruled out for the run and the next route takes over.

**Switching rules** (`agent/loop.py:303–369`):

| Failure | Action |
|---|---|
| 429 rate limit | Record a cooldown from the `retry-after` header (process-wide, so the next visitor skips it too), switch route |
| All routes cooling | Wait for the soonest one, up to 60s total, then give a friendly error |
| 401 bad key | Rule out that key for this run |
| Model retired / not found | Rule out that model on every key |
| 413 request too large | Cool down 60s and rule out the model (its per-minute budget is too small) |
| Malformed tool call (Groq 400) | Repair from `failed_generation`; else retry with a correction; then switch model |
| 5xx / timeout / connection | Rule out the provider for this run |

Every switch shows in the trace, for example "openai/gpt-oss-120b (Groq) is rate-limited; switching to openai/gpt-oss-20b (Groq)".

## 7. The tools (`agent/tools.py`)

All tools share a per-run `ToolContext` (`:19`): resolved city, preferences, every place found (by ID), weather and air quality. That shared state is how the validator knows which place IDs are real.

| Tool | Final? | What it does | External source |
|---|---|---|---|
| `parse_preferences` | | Parses budget and time window, maps free-text constraints (regex), infers energy from mood, geocodes city and neighbourhood, flags vague or ambiguous input, records assumptions | Open-Meteo geocoding, Nominatim |
| `ask_clarifying_question` | ✅ | One question with 2–4 quick replies; at most 2 per run | none |
| `get_weather` | | Hourly rain/temperature, sunset, air quality for that Saturday | Open-Meteo forecast + air quality; MET Norway if Open-Meteo fails |
| `get_activity_options` | | Real places for the interests; drops bars if no-alcohol; sorts quiet first if avoiding crowds | Overpass → Nominatim → curated |
| `get_food_options` | | Food spots; veg-only first for vegetarians | Overpass → Nominatim → curated |
| `search_events` | | Web results for events that Saturday (marked unverified); offered only if a Tavily key exists | Tavily |
| `estimate_cost` | | Prices a draft: places + travel, vs budget | none (rules) |
| `validate_plan` | | Dry-runs every check on a draft (§8) | none (rules) |
| `submit_final_plan` | ✅ | Validates, then adds real road routes, Wikipedia blurbs and map links | OSRM, Wikipedia/Wikidata |

**Schemas accept `null`** for optional fields (`_nullable`, `:205`). Some models send `null` for unused options, and Groq rejects any call that doesn't match the schema exactly.

## 8. Validation in depth: `validate_plan` and `submit_final_plan`

### What it is

`validate_plan` (`agent/tools.py:604`) is a thin tool wrapper around `planning.validate()` (`agent/planning.py:165`). It's deterministic Python: no LLM, same input, same answer. It returns:

```json
{"ok": false,
 "fails":    ["Only 0 min between La Bonita Confiteria and Rose Garden but travel takes ~12 min (auto)."],
 "warnings": ["Veg menu at Dolci is not verified in OSM (likely_veg_options)."],
 "totals":   {"places_inr": 900, "travel_inr": 92, "total_inr": 992, "travel_min": 31, "span_min": 240}}
```

- **Fails** are hard errors: the plan is unrealistic or breaks a constraint.
- **Warnings** are acceptable but must be explained to the user, and they become trade-offs.

### Why the LLM isn't trusted with this

LLMs are unreliable at exactly these things: clock arithmetic, distances, reading opening-hours strings, adding costs, and not inventing a place. Code does them perfectly, cheaply and in a way tests can check. The LLM keeps the parts code can't do: choosing what suits a "tired but wants fun" mood, and explaining why.

### The checks, in order

| # | Check | Result | Code |
|---|---|---|---|
| 1 | Plan has items; times are valid `HH:MM` | fail | `planning.py:170–177` |
| 2 | Each item ends after it starts; no overlap with the previous one | fail | `:178–182` |
| 3 | Starts and ends inside the user's free window (±15 min) | fail | `:184–189` |
| 4 | **Every `place_id` was returned by a search tool** (no invented venues) | fail | `:196–199` |
| 5 | A stop at a real place lasts at least 15 min (`MIN_STOP_MIN`); no "10-minute wind-down" filler | fail | `:203–204` |
| 6 | Each hop ≤ 45 min (`MAX_LEG_MIN`) | fail | `:208–209` |
| 7 | Gap between stops ≥ travel time (−5 min slack) | fail | `:210–211` |
| 8 | Open at that time on Saturday (parsed OSM `opening_hours`) | fail if closed, warning if unknown (parks exempt) | `:212–216` |
| 9 | Vegetarian: no meat-focused place | fail; warning if veg is unverified | `:217–222` |
| 10 | Avoid crowds: no "high"-crowd place | fail | `:223–224` |
| 11 | No alcohol: no bar or pub | fail | `:225–226` |
| 12 | Rain ≥ 60% at an outdoor stop | warning ("mention an indoor Plan B") | `:227–230` |
| 13 | Air quality > 150 at an outdoor stop | warning | `:231–234` |
| 14 | Total > budget × 1.25 | fail; over budget by less → warning ("explain the trade-off") | `:237–244` |
| 15 | More stops than the pace allows (relaxed 3, balanced 4, packed 6) | warning | `:246–249` |
| 16 | Low energy and over 60 min of travel in total | warning | `:250–252` |

**Budgets for groups.** Costs are estimated for the whole group, so `budget_inr` is always the **group total**. `parse_preferences` reads the budget as **per person** unless it says "total", "for all of us" and similar (or the model passes `budget_basis: "total"`). That matches the form's "Budget per person" label. The reading is shown in the plan's assumptions, e.g. "Budget read as ₹1500 per person × 2 people = ₹3000 in total."

**Re-checking limit.** After 3 `validate_plan` calls in a run (`MAX_VALIDATIONS`), the result carries a `next_step` telling the model to submit. `submit_final_plan` re-runs every check anyway, so extra validation only costs LLM calls.

**How travel time is estimated** (`travel_leg`, `planning.py:105`):
- straight-line distance × 1.3 for roads;
- under 1 km is a walk at about 13 min/km;
- auto/cab at 18 km/h + 5 min to hail;
- metro at 14 km/h + 10 min;
- own vehicle at 20 km/h + 8 min to park.

After acceptance, `submit_final_plan` replaces these with **real OSRM road times** and warns if a gap is tighter than the real route.

**How opening hours are read** (`saturday_hours`, `planning.py:44`): handles the common OSM forms (`Mo-Su 09:00-21:00`, `Sa 10:00-14:00; Su off`, `24/7`, multiple ranges, holiday tags like `Mo-Su,PH 08:00-22:00`, open-ended `11:00+`, and rules separated by commas as well as semicolons, e.g. `Tu-Fr 10:00-18:00, Sa-Su 10:00-20:00, PH closed`). Anything it can't parse becomes *unknown*: a warning, never a false "closed". (An earlier version read `PH` day lists and `11:00+` as closed, which made the model re-plan around open cafés; and comma-separated rules as one rule, which marked Victoria Memorial in Kolkata closed on a Saturday. Both found in live runs and fixed.)

### The validate → reject → fix loop

```mermaid
flowchart TD
    D[Model drafts plan] --> S[submit_final_plan]
    S --> W{every item has<br/>why_it_fits?}
    W -- no --> E1[ToolError: missing why_it_fits] --> D
    W -- yes --> V[planning.validate]
    V --> OK{fails?}
    OK -- none --> ENR[Add OSRM routes · Wikipedia · map links] --> PLAN[Plan returned to user<br/>warnings shown as caveats]
    OK -- some, rejections < 2 --> E2[ToolError: Plan rejected, fix and resubmit + reasons] --> D
    OK -- some, already rejected twice --> ENR2[Accept anyway,<br/>fails shown as warnings] --> PLAN
```

- The model gets the exact reasons ("only 0 min between X and Y but travel takes ~12 min"), so it can make a targeted fix.
- After 2 rejections (`MAX_REVISIONS`, `tools.py:18`) the plan is accepted with the problems listed as visible warnings. The user always gets an answer, with honest caveats, instead of an endless loop.
- The demo video shows this loop: the first draft is rejected for a too-tight gap, and the agent fixes it.

## 9. External services and data sources

**12 external services are called at runtime**, plus 2 that are only links or map tiles. All are free except DeepSeek (paid, optional); 4 need keys.

| # | Service | Used for | Key? | Code |
|---|---|---|---|---|
| 0 | **DeepSeek** | LLM (primary when a key is set) | yes (optional, paid) | `agent/config.py`, `agent/loop.py` |
| 1 | **Groq** | LLM (first fallback; primary without DeepSeek) | yes | same |
| 2 | **OpenRouter** | LLM (backup) | yes (optional) | same |
| 3 | **Open-Meteo Geocoding** | City → coordinates | no | `agent/geo.py:54` |
| 4 | **Open-Meteo Forecast** | Hourly weather, sunset. Retried once on 429/5xx/timeouts | no | `agent/geo.py:137` |
| 4b | **MET Norway Locationforecast** (`api.met.no`) | Backup weather when Open-Meteo fails (it failed twice on Render; most likely rate-limiting of the shared hosting addresses, not confirmed). Reshaped to Open-Meteo's format; 6-hour blocks a few days out; rain chance estimated from forecast precipitation; sunrise/sunset computed locally (NOAA equations, `:188`) | no (identifying User-Agent) | `agent/geo.py:232` |
| 5 | **Open-Meteo Air Quality** | US AQI forecast | no | `agent/integrations.py:99` |
| 6 | **OSM Overpass** (2 mirrors) | Places by category near the city or neighbourhood | no | `agent/geo.py:16–18` |
| 7 | **OSM Nominatim** | Neighbourhood geocoding; place search when Overpass is down. Throttled to 1 request/s per its policy | no | `agent/geo.py:20`, `:113` |
| 8 | **OSRM** (public demo server) | Real road routes, times and route line | no | `agent/integrations.py:30` |
| 9 | **Wikipedia / Wikidata** | Short descriptions and photos of famous stops | no | `agent/integrations.py:60` |
| 10 | **Tavily** | Web search for that Saturday's events | yes (optional) | `agent/integrations.py:132` |
| — | Google Maps | Links only ("open in Maps", full route); no API calls | no | `agent/integrations.py:149–151` |
| — | CARTO basemaps | Map tiles (light/dark) in the browser | no | `ui/plan_view.py:173` |

**Data that isn't from an API:**
- `data/fallback/{bangalore,delhi,mumbai}.json`: curated places, used when OSM is down or returns fewer than 3 results.
- Cost and crowd **heuristics** (`agent/places.py:15`): OSM has no prices or crowd data, so each category has a typical per-person cost and crowd level (park ₹0/medium, museum ₹100/low, pub ₹900/high, …). They're labelled as estimates everywhere.

**Being a good API citizen:** a 1-hour in-memory cache for every geo/weather/places call (`agent/geo.py:29`), a descriptive User-Agent, and Nominatim throttling.

## 10. Failure handling summary

| What fails | What the user sees |
|---|---|
| LLM key invalid, model retired, rate limit | Automatic switch to another key/model/provider, noted in the trace |
| Every LLM route exhausted | Friendly message: wait ~30s or add your own key |
| Weather API down | Open-Meteo retried once, then MET Norway (the trace says "via MET Norway (backup)"). If both fail, the plan continues assuming fair weather with an indoor Plan B, and the trace shows both errors |
| Air quality API down | Retried once, then the plan continues without AQI |
| Overpass down | Nominatim, then curated data |
| City not found / ambiguous | Clarifying question with suggestions |
| Vague input | Clarifying question with 2–4 quick replies |
| Plan breaks a rule | Rejected with reasons, fixed by the model; after 2 tries, shown with warnings |
| Model replies in prose | Nudged; second time, handed to another model; then a friendly error |
| Agent exceeds 12 steps | Friendly error suggesting simpler constraints |
| Tavily missing or failing | Event search hidden or skipped; plan continues |

## 11. The web app (`app.py`)

**Streamlit's execution model:** the whole script re-runs on every interaction. Three kinds of state:

| State | Scope | Used for |
|---|---|---|
| Local variables | One rerun | Layout |
| `st.session_state` | One visitor | Conversation, tool context, trace, plans, refine message |
| `@st.cache_resource` (`app.py:86`) | All visitors | Global rate-limit queue, 30-minute response cache, lock |

**Flow:**
1. The form's submit only stores the request (`ss.pending`).
2. Further down the script, a pending request starts the run (`app.py:334`).
3. `run_and_rerun` (`:162`) checks rate limits (15 per visitor per hour; 40 per 10 minutes overall), runs the agent inside a `st.status` box that streams trace lines, caches the result, then reruns to show the plan.
4. The chat box (`:432`) adds follow-ups to the same conversation.

**Other features:** a 🎲 Surprise me button; `?plan=` share links (plan compressed into the URL, no database); `.ics`, Markdown and WhatsApp exports; a packing checklist; light/dark theme; Help dialog; bring-your-own-key in the sidebar.

**Safety:** all model-generated text is HTML-escaped before rendering, links must be `http(s)` (`safe_url`), and API keys stay on the server.

## 12. The MCP server (`mcp_server.py`)

**MCP (Model Context Protocol)** lets AI apps discover and call external tools. Here **Claude is the agent** and the planner is one of its tools.

| MCP tool | Backed by |
|---|---|
| `plan_saturday` | The full `run_agent` loop (run in a worker thread so the async server isn't blocked). Each step is sent as an MCP **progress** message, so clients can show the trace live |
| `saturday_weather` | `parse_preferences` + `get_weather` |
| `find_places` | `parse_preferences` + `get_activity_options` + `get_food_options` |

Besides tools, it offers:
- **a prompt**, `plan_my_saturday` (city, who, vibe, budget, time): a ready-made request that asks for anything missing, calls `plan_saturday`, and presents the itinerary;
- **two resources**: `planner://last-plan` (the last plan made for this client, kept in memory) and `planner://about` (data sources and limits).

Errors meant for the user (rate limit, busy, unknown city) are re-raised as the SDK's `ToolError` (`_plain_errors`), because the SDK hides the text of any other exception.

**Transports:**
- **stdio:** the client launches the script locally, so no auth is needed.
- **Streamable HTTP**, local (`--http`) or hosted (`--http --public-url URL`, or `RENDER_EXTERNAL_URL` on Render), with **demo bearer-token auth**:
  - static tokens from `MCP_DEMO_TOKENS`, compared in constant time; 401 without a valid token;
  - per client: 10 plans and 60 lookups an hour; in total: 60 plans an hour (caps the LLM bill); 3 plans at once (`MCP_*` env vars change these);
  - local mode listens on 127.0.0.1; hosted mode listens on 0.0.0.0 but only accepts requests whose `Host` is the public host (DNS-rebinding check, 421 otherwise);
  - **stateless** HTTP: no server-side session, so a free instance that sleeps or restarts doesn't break connected clients;
  - open routes: `/health` (for the host's health check) and `/` (how to connect).
- **Hosting:** `Dockerfile.mcp` (the agent plus the MCP SDK, no Streamlit) and a second service in `render.yaml`.

This is a demo, not production security. Production would use OAuth (short-lived, scoped, revocable tokens tied to a user).

## 12b. Group planning (`agent/group.py`)

The **👥 Group** tab plans one Saturday for several people. Each person gets a row: name, budget, free from/until, energy, interests, diet, other constraints.

- **Merge before the LLM sees anything** (`merge()`), with plain rules the user can check in a live preview:
  - budget = the **lowest** budget, sent as "₹X each" (so the total is X × people);
  - time window = the **overlap** of everyone's free time; under 60 minutes is a conflict and the button is disabled;
  - constraints and diets = the **union** (one vegetarian makes the whole plan vegetarian), with a note on who asked;
  - interests = shared ones first, then each person's first choice;
  - pace = the **lowest** energy in the group.
- **Fairness check** (`fairness()`), run inside `validate_plan` and `submit_final_plan`: every person must have at least one stop tagged `for_members` with their name (or "everyone") that matches one of their interests, by place category or by keyword. A plan that leaves someone out is rejected like any other rule, and the model fixes it.
- The plan view shows "👥 for Asha, Meera" on each stop, "Why it fits the group", and a panel counting stops per person.

Why merge in code: the rules are deterministic and explainable ("budget is ₹800 each because Ravi's is lowest"); the LLM only plans within them.

## 12c. Using other MCP servers (`agent/mcp_client.py`)

The agent can also be an MCP **client**. `MCP_SERVERS` (JSON) lists servers, local commands (stdio) or URLs (HTTP with optional headers). Their tools are added to the agent's tool list as `mcp_<server>__<tool>`.

- `MCPBridge` keeps each connection open on a background event loop, so tool calls from the agent thread are quick.
- Safety: URLs are checked before any call (http/https only; private, loopback and cloud-metadata addresses refused); at most **3** outside calls per plan; an identical repeated call is reused, not counted; results are cut to 3,000 characters and marked as **untrusted data**, and the prompt says never to follow instructions found in them.
- A server that fails to start is reported in the trace and skipped; the planner works without it.
- Tested with the official fetch server: the agent opened event pages, saw the comedy shows were on Sunday, and picked a Saturday music night instead.

Not on by default in the hosted app (the fetch server isn't in the image, and fetching arbitrary pages from a public server needs care).

## 13. Testing and evaluation

### Offline regression tests (`tests/`, 78 tests, about 2s)

A **regression test** re-checks behaviour that already works, so a later change can't silently break it. These tests run with **no network and no real LLM**:

- `conftest.py` stubs every external API (geocode knows only Bengaluru, OSM is "down" so curated data is used, weather is dry and sunny).
- A **scripted fake LLM** returns a fixed sequence of tool calls, so tests are fast, free and deterministic.

| File | What it locks in |
|---|---|
| `test_planning.py` | Budget/time parsing, opening hours, travel modes, every validation rule (unknown place ID rejected, too far, outside window, constraints, stops under 15 min) |
| `test_parsing.py` | Preference parsing, group budgets (per person vs total), opening hours incl. holiday tags and open-ended times, repeated assumptions dropped, validate-then-submit hint |
| `test_agent.py` | Full run including a **rejected draft then fix**; unknown city → question; missing key handled gracefully |
| `test_routes.py` | Fallback routing: DeepSeek primary then Groq then OpenRouter (and `LLM_PRIMARY=groq`), DeepSeek thinking turned off, out-of-credit 402 → next provider, bad key → next key, retired model skipped, rate limit → OpenRouter, everything limited → friendly error, 413, malformed tool calls, cooldown carried to the next run, null optional args, draft stubbing |
| `test_app.py` | The Streamlit app renders a plan and handles refinement; no-key hint |
| `test_features.py` | Share links (round trip, rejects garbage and oversized data), `safe_url` blocks `javascript:`, packing list, model fallback, eval harness |
| `test_mcp.py` | Demo tokens accepted/rejected, per-client and total rate limits, busy limit, hosted HTTP app (health, 401, Host check), tools, prompt and resources over an in-process client |
| `test_weather.py` | Rate-limited Open-Meteo retried then MET Norway used (6-hour blocks spread to hours, showers → rain estimate), source shown in the trace, both down → both errors reported, no retry on other 4xx, computed sunrise/sunset match published times |
| `test_group.py` | Group merge rules (lowest budget, shared time window, union of constraints, lowest energy), no-overlap conflict, messy table rows, fairness check (everyone covered, interest matching), submit rejects an unfair plan then accepts the fix |
| `test_mcp_client.py` | Outside MCP servers: tool naming and schemas, result truncation, errors, private/metadata URLs blocked, 3-call limit, repeated calls reused, blocked calls not counted, no servers configured |
| `test_recovery.py` | Malformed tool calls repaired from 5 broken formats, unknown tools never run, retry hint not stored, rejected draft shown as a revision, prose replies handed to another model, lenient args and names |

### Live evals (`evals/run_evals.py`)

7 scenarios run against the **real model and live data**. They check **properties** of the result, not exact wording, because a correct plan can be phrased many ways:

| Scenario | Properties checked |
|---|---|
| `brief` | is a plan · places are real · why-it-fits on every item · inside window · trade-offs + Plan B · within budget (×1.1) · no meat-focused · no high-crowd · ≤ 4 stops · parsed low energy |
| `vague` / `unknown_city` | asks a clarifying question with 2–4 options |
| `tiny_budget` | within a ₹150 budget, veg respected |
| `family_metro` | no bars · ≥ 2 stops · parsed metro and group of 4 |
| `no_alcohol_nightlife` | no bars despite "nightlife" · within budget |
| `area_walk` | within budget · parsed walking |

Flags: `--model` compares models, `--repeat N` measures consistency, `--only` runs a subset.

### LLM-as-judge: not used (yet)

The checks above are **deterministic code**, which suits objective properties (budget, times, constraints). They can't judge *subjective quality*: does the "why it fits" actually connect to the user's mood? Is the plan enjoyable? Is the Plan B sensible?

**LLM-as-judge** means a second model call grades the output against a rubric, for example scoring relevance, specificity and honesty from 1 to 5 with a reason. To add it here:
1. add a `judge(plan, prefs)` check in `evals/run_evals.py` that sends the plan and a rubric to a strong model and asks for JSON scores;
2. fail the scenario if any score falls below a threshold;
3. validate the judge itself against a few hand-labelled plans.

The trade-offs are extra cost and latency, and judges have biases (favouring longer answers, or their own model's style).

## 14. Known limitations

- **Crowd levels and costs are category heuristics,** not live data.
- **Veg status relies on OSM tags,** which are often missing. Unverified places are flagged, not hidden.
- **Opening hours** are only as good as OSM's, and are unknown for many places.
- **Latency:**
  - about 45–60s per plan on Groq;
  - 2–4 minutes on free OpenRouter models;
  - Overpass/Nominatim lookups take 10–30s.
- **Free-tier limits:** Groq allows about 8K tokens a minute and about 100 requests a day per model, and a plan uses about 6 requests. Bursts trigger fallbacks.
- **Events** come from web search and aren't verified against the date.
- **The Render free tier** sleeps when idle, so the first load takes up to a minute.

## 15. How it would scale

- A paid, faster model and fewer LLM turns (merge search tools; plan in a single structured-output call when input is clear).
- A shared cache (Redis) for geocoding, places and weather per city; precomputed place lists for popular cities.
- A job queue (e.g. a worker plus server-sent events) instead of running the agent inside the web request.
- Real OAuth for the MCP endpoint; per-user quotas.
- Tracing to an observability tool (Langfuse or OpenTelemetry) instead of the in-app trace only.
- LLM-as-judge evals in CI on a fixed scenario set.
