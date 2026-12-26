"""Perfect Saturday Planner: Streamlit UI."""
from __future__ import annotations

import copy
import hashlib
import json
import random
import threading
import time as _time
from collections import deque
from datetime import time, timedelta
from html import escape

import streamlit as st

from agent import group as grouping
from agent.config import PROVIDERS, load_settings
from agent.geo import next_saturday
from agent.loop import new_conversation, run_agent
from agent.tools import ToolContext
from ui import plan_view, share_link, theme
from ui.help import show_help
from ui.styles import CSS

st.set_page_config(page_title="Perfect Saturday Planner", page_icon="🌤️", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)

MAX_INPUT = 1000
MOODS = ["😴 Tired", "😌 Chill", "🙂 Curious", "⚡ Energetic", "💕 Romantic", "🥳 Social", "🧘 Need quiet"]
INTERESTS = ["🍜 food", "🎶 music", "🚶 walks", "🌿 nature", "🎨 art", "🏛️ history", "📚 books", "🎬 movies", "🎳 games", "🛍️ shopping", "🎭 theatre", "🌙 nightlife"]
CONSTRAINTS = ["🥦 vegetarian", "🌱 vegan", "🤫 avoid crowded places", "🚫🍺 no alcohol", "🦵 less walking", "📍 nothing too far", "🧒 kid friendly"]
PACE = {"🐢 Relaxed": "relaxed", "⚖️ Balanced": "balanced", "🚀 Packed": "packed"}
TRANSPORT = {"🛺 Auto/cab": "auto", "🚇 Metro/bus": "public", "🚗 Own vehicle": "own", "🚶 Walk": "walk"}
GROUP = {"🧍 Solo": "solo", "💑 Couple": "couple", "👯 Friends": "friends", "👨‍👩‍👧 Family": "family"}
GROUP_EXAMPLE = [  # the Group tab starts with an example the user edits
    {"name": "Asha", "budget": 1500, "start": time(15, 0), "end": time(21, 0), "diet": "vegetarian", "interests": "books, coffee", "energy": "medium"},
    {"name": "Ravi", "budget": 800, "start": time(16, 0), "end": time(22, 0), "diet": "none", "interests": "comedy, street food", "energy": "low"},
    {"name": "Meera", "budget": 2000, "start": time(14, 0), "end": time(20, 0), "diet": "none", "interests": "art, walks, coffee", "energy": "high"},
]
SESSION_LIMIT = (15, 3600)   # runs per session per hour
GLOBAL_LIMIT = (40, 600)     # runs across all visitors per 10 min on the server's key (BYOK users are exempt)
CACHE_TTL = 30 * 60          # identical requests replay from cache for 30 min
REFINE = ["💸 Make it cheaper", "🐢 More relaxed", "🌧️ Rain-proof it", "🍽️ Better food stop", "🔀 Totally different plan"]

PRESETS = {
    "🎧 Brief example": {"structured": {
        "city": "Bangalore", "budget": 2000, "available_time": "4 hours",
        "mood": "tired but wants to do something fun", "interests": ["food", "music", "walks"],
        "constraints": ["vegetarian", "avoid crowded places"]}},
    "🤷 Vague": {"text": "plan something fun for my saturday"},
    "💸 ₹150 budget": {"text": "I'm in Mumbai with only ₹150 for 5 hours this afternoon. I love the sea and art. Vegetarian."},
    "👨‍👩‍👧 Delhi family": {"text": "Delhi, family of 4 with two kids, ₹4000 total, 10am to 4pm, history and parks, no alcohol, energetic! We'll take the metro."},
    "☕ Indiranagar, walking": {"text": "Bangalore, around Indiranagar, ₹1200, free 4pm-9pm, coffee, books and a quiet dinner, happy to walk."},
    "❓ Unknown city": {"structured": {"city": "Zorblaxia", "budget": 1500, "available_time": "3 hours", "interests": ["walks"]}},
}


def surprise() -> dict:
    """A random but sensible Saturday, for the 🎲 button."""
    city = random.choice(["Bangalore", "Mumbai", "Delhi", "Pune", "Hyderabad", "Chennai", "Kolkata", "Jaipur"])
    start = random.choice([10, 11, 14, 15, 16, 17])
    return {"structured": {
        "city": city, "budget": random.choice([500, 800, 1200, 1500, 2000, 3000]),
        "available_time": f"{start}:00-{min(start + random.choice([3, 4, 5]), 22)}:00", "start_time": f"{start}:00",
        "mood": random.choice(["curious and up for anything", "chill, want to unwind", "energetic", "a bit tired but social", "romantic"]),
        "interests": random.sample(["food", "music", "walks", "art", "history", "books", "nature", "games", "theatre"], k=random.choice([2, 3])),
        "constraints": random.sample(["vegetarian", "avoid crowded places", "no alcohol", "nothing too far"], k=random.choice([0, 1, 2])),
        "pace": random.choice(["relaxed", "balanced", "packed"]),
    }}


def strip_icon(label: str) -> str:
    return label.split(" ", 1)[1] if " " in label else label


# ----------------------------- state -----------------------------
ss = st.session_state
for k, v in {"conv": None, "ctx": None, "trace": [], "outcome": None, "pending": None, "plans": [], "view": None,
             "byok": {}, "refine": None, "elapsed": 0.0}.items():
    ss.setdefault(k, v)
RESTORE_KEYS = ("conv", "ctx", "trace", "outcome", "plans", "view", "byok", "elapsed", "usage")


def start_run(payload: dict):
    ss.pending = payload


def start_surprise():
    ss.pending = surprise()


@st.cache_resource
def shared_state() -> dict:
    """Process-wide state shared by all visitors: global rate limit + response cache."""
    return {"runs": deque(), "cache": {}, "lock": threading.Lock(), "theme_stash": {}}


def rate_limit_message() -> str | None:
    now = _time.time()
    ss.run_times = [t for t in ss.get("run_times", []) if now - t < SESSION_LIMIT[1]]
    if len(ss.run_times) >= SESSION_LIMIT[0]:
        return f"You've planned {SESSION_LIMIT[0]} Saturdays in the last hour 🙂 Take a break, or add your own free key in the sidebar."
    if not settings.byok:
        sh = shared_state()
        with sh["lock"]:
            while sh["runs"] and now - sh["runs"][0] > GLOBAL_LIMIT[1]:
                sh["runs"].popleft()
            if len(sh["runs"]) >= GLOBAL_LIMIT[0]:
                return "The demo is busy (shared free LLM quota). Try again in a few minutes, or add your own free Groq key in the sidebar."
            sh["runs"].append(now)
    ss.run_times.append(now)
    return None


def cache_key(message: str, day) -> str:
    raw = json.dumps([message, str(day), settings.base_url, settings.model, bool(settings.tavily_api_key)], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def cache_get(key: str) -> dict | None:
    sh = shared_state()
    with sh["lock"]:
        hit = sh["cache"].get(key)
        if hit and _time.time() - hit["t"] < CACHE_TTL:
            return copy.deepcopy(hit)
    return None


def cache_put(key: str):
    sh = shared_state()
    with sh["lock"]:
        if len(sh["cache"]) > 200:
            sh["cache"].clear()
        sh["cache"][key] = copy.deepcopy({"t": _time.time(), "trace": ss.trace, "outcome": ss.outcome, "conv": ss.conv,
                                          "ctx": ss.ctx, "elapsed": ss.elapsed, "usage": ss.get("usage")})


def user_message(payload: dict) -> str:
    if "group" in payload:
        g = payload["group"]
        return grouping.request_message(g["members"], g["merged"], g["base"])
    if "structured" in payload:
        return "Plan my Saturday. My preferences (JSON):\n" + json.dumps(payload["structured"], ensure_ascii=False)
    return payload["text"][:MAX_INPUT]


def fmt_event(ev: dict) -> str | None:
    """Trace lines are rendered as HTML; everything from the model or OSM is escaped."""
    t = ev["type"]
    if t == "thought":
        txt = escape(ev["text"].replace("\n", " "))
        return f"💭 <i>{txt[:240]}{'…' if len(txt) > 240 else ''}</i>"
    if t == "llm":
        return f"🧠 model → {escape(ev['text'].replace('model chose ', ''))} · {ev['ms'] / 1000:.1f}s"
    if t == "tool_start":
        return f"🔧 <b>{escape(ev['name'])}</b>({escape(ev['args'])})"
    if t == "tool_end":
        icon = "🔁" if ev["error"] == "rejected" else "⚠️" if ev["error"] else "✅"
        return f"&nbsp;&nbsp;&nbsp;↳ {icon} {escape(ev['summary'])} · {ev['ms'] / 1000:.1f}s"
    if t == "recovered":  # a problem the agent handled by itself
        return f"↻ <i>{escape(ev['text'])}</i>"
    if t == "warn":
        return f"⚠️ {escape(ev['text'])}"
    return None


theme.restore(shared_state()["theme_stash"])
settings = load_settings(ss.byok)


def run_and_rerun(container, key: str | None = None):
    blocked = rate_limit_message()
    if blocked:
        ss.outcome = {"type": "error", "message": blocked}
        st.rerun()
    t0 = _time.time()
    with container.status("🤖 Planning…", expanded=True) as status:
        for line in ss.trace:
            status.markdown(line, unsafe_allow_html=True)

        def emit(ev):
            if ev["type"] == "status":
                status.update(label=f"🤖 {ev['text']}", expanded=True)
                return
            line = fmt_event(ev)
            if line:
                ss.trace.append(line)
                status.markdown(line, unsafe_allow_html=True)

        outcome = run_agent(settings, ss.ctx, ss.conv, emit)
        ss.outcome = outcome
        ss.elapsed = _time.time() - t0
        ss.usage = {**(outcome.get("usage") or {}), "model": outcome.get("route") or outcome.get("model")}
        if outcome["type"] == "plan":
            ss.plans.append(outcome["plan"])
            ss.view = len(ss.plans) - 1
        label = {"plan": "✅ Plan ready", "clarify": "❓ Need one detail", "error": "❌ Stopped"}[outcome["type"]]
        status.update(label=label, state="error" if outcome["type"] == "error" else "complete", expanded=False)
    if key and outcome["type"] in ("plan", "clarify"):
        cache_put(key)
    st.rerun()


# ----------------------------- sidebar -----------------------------
with st.sidebar:
    theme.toggle(shared_state()["theme_stash"], RESTORE_KEYS)
    if st.button("❓ Help & how to run", width="stretch"):
        show_help()
    st.markdown("### ⚙️ Settings")
    with st.expander("🔑 Use your own API key", expanded=not settings.api_key):
        st.caption("Optional. Any OpenAI-compatible provider. Your key stays in this browser session only.")
        prov = st.selectbox("Provider", list(PROVIDERS) + ["Custom"], index=0)
        base_url = st.text_input("Base URL", PROVIDERS.get(prov, ("", ""))[0], disabled=prov != "Custom")
        model = st.text_input("Model", PROVIDERS.get(prov, ("", settings.model))[1] if prov != "Custom" else settings.model)
        key = st.text_input("API key", type="password", placeholder="gsk_… / sk-or-…")
        tav = st.text_input("Tavily key (optional, for events)", type="password", placeholder="tvly-…")
        c1, c2 = st.columns(2)
        if c1.button("Save", width="stretch"):
            ss.byok = {"api_key": key.strip(), "base_url": base_url.strip(), "model": model.strip(), "tavily_api_key": tav.strip()}
            st.rerun()
        if c2.button("Clear", width="stretch"):
            ss.byok = {}
            st.rerun()

    st.markdown("### 🔌 Integrations")
    st.markdown(
        "\n".join([
            f"- {'✅' if settings.api_key else '❌'} **LLM**: `{settings.model}` on {settings.provider_name}{' (your key)' if settings.byok else ''}",
            *([f"- 🔁 **Fallbacks**: {settings.describe()}"] if settings.api_key and len(settings.routes) > 1 else []),
            "- ✅ **Places**: OpenStreetMap (Overpass / Nominatim)",
            "- ✅ **Weather, sunset & air quality**: Open-Meteo (MET Norway backup)",
            "- ✅ **Road routes**: OSRM",
            "- ✅ **Place blurbs & photos**: Wikipedia",
            f"- {'✅' if settings.tavily_api_key else '⚪'} **Live events**: Tavily{'' if settings.tavily_api_key else ' (add a key)'}",
            "- ✅ **Export**: calendar, Markdown, WhatsApp, Google Maps",
        ])
    )
    with st.expander("🛠️ How it works"):
        st.markdown(
            "An LLM agent plans the day by calling tools: `parse_preferences`, `ask_clarifying_question`, `get_weather`, "
            "`get_activity_options`, `get_food_options`, `search_events`*, `estimate_cost`, `validate_plan`, `submit_final_plan`.\n\n"
            "`validate_plan` checks the time window, budget, travel time between stops, Saturday opening hours, diet, crowd and "
            "alcohol constraints, pace, rain and air quality. The final plan is re-validated on the server before it's shown.\n\n"
            "If live data fails it falls back to a curated list (Bangalore, Mumbai, Delhi).\n\n*with a Tavily key"
        )
    if ss.plans and st.button("🔄 Start over", width="stretch"):
        for k in ("conv", "ctx", "outcome", "view"):
            ss[k] = None
        ss.trace, ss.plans = [], []
        st.rerun()

# ----------------------------- hero -----------------------------
sat = next_saturday()
_, hcol = st.columns([6, 1])
if hcol.button("❓ Help", width="stretch", key="help_top"):
    show_help()
st.markdown(
    '<div class="hero"><h1>🌤️ Perfect Saturday Planner</h1>'
    "<p>Tell me your city, budget, time and mood. An AI agent finds real places, checks the weather, opening hours, "
    "travel and your budget, then explains why each stop fits you.</p></div>",
    unsafe_allow_html=True,
)

if "plan" in st.query_params:
    shared = share_link.decode(st.query_params["plan"])
    if shared:
        st.info("📨 Someone shared this Saturday plan with you.", icon="💌")
        with st.container(border=True):
            try:
                plan_view.render(shared, key="shared")
            except Exception:
                st.error("This shared plan couldn't be displayed.")
    else:
        st.error("This share link is broken or incomplete.")
    if st.button("✨ Plan my own Saturday", type="primary"):
        st.query_params.clear()
        st.rerun()
    st.stop()

if not settings.api_key:
    st.warning("No LLM key configured on this server. Open **🔑 Use your own API key** in the sidebar (a free Groq key works). "
               "Click **❓ Help** for how to get one.", icon="🔑")

# ----------------------------- input -----------------------------
has_result = bool(ss.plans) or ss.outcome is not None
with st.expander("✏️ Plan a Saturday" if not has_result else "✏️ Plan a different Saturday", expanded=not has_result):
    st.markdown("**Try one:**")
    pcols = st.columns(len(PRESETS) + 1)
    for col, (name, payload) in zip(pcols, PRESETS.items()):
        col.button(name, on_click=start_run, args=(payload,), width="stretch")
    pcols[-1].button("🎲 Surprise me", on_click=start_surprise, width="stretch", help="A random city, mood and interests")

    tab_form, tab_text, tab_group = st.tabs(["✨ Quick form", "💬 Describe it", "👥 Group"])
    with tab_form:
        with st.form("prefs", border=False):
            c1, c2, c3 = st.columns([2, 2, 1.4])
            city = c1.text_input("City", "Bangalore")
            area = c2.text_input("Neighbourhood (optional)", placeholder="e.g. Indiranagar, Bandra, Hauz Khas")
            saturdays = [sat + timedelta(days=7 * i) for i in range(4)]
            day = c3.selectbox("Which Saturday", saturdays, format_func=lambda d: d.strftime("%a %d %b") + (" (this one)" if d == sat else ""))

            c1, c2 = st.columns(2)
            window = c1.slider("Free between", min_value=time(6, 0), max_value=time(23, 30), value=(time(15, 0), time(19, 0)), step=timedelta(minutes=30), format="HH:mm")
            budget = c2.slider("Budget per person (₹)", 0, 10000, 2000, step=100)

            c1, c2 = st.columns([1, 3])
            people = c1.number_input("People", 1, 20, 1)
            group = c2.segmented_control("Going as", list(GROUP), default="🧍 Solo")
            c1, c2 = st.columns(2)
            pace = c1.segmented_control("Pace", list(PACE), default="⚖️ Balanced")
            transport = c2.segmented_control("Getting around", list(TRANSPORT), default="🛺 Auto/cab")

            mood_pick = st.pills("Mood", MOODS, default="😴 Tired")
            mood_more = st.text_input("Anything else about your mood?", "but wants to do something fun")
            interests = st.pills("Interests", INTERESTS, selection_mode="multi", default=["🍜 food", "🎶 music", "🚶 walks"])
            constraints = st.pills("Constraints", CONSTRAINTS, selection_mode="multi", default=["🥦 vegetarian", "🤫 avoid crowded places"])

            if st.form_submit_button("Plan my Saturday ✨", type="primary", width="stretch"):
                ss.pick_day = day
                start_run({"structured": {
                    "city": city, "area": area or None, "budget": budget,
                    "available_time": f"{window[0]:%H:%M}-{window[1]:%H:%M}", "start_time": f"{window[0]:%H:%M}",
                    "mood": " ".join(x for x in [strip_icon(mood_pick).lower() if mood_pick else "", mood_more] if x).strip(),
                    "interests": [strip_icon(i) for i in interests or []],
                    "constraints": [strip_icon(c) for c in constraints or []],
                    "group_size": people, "group_type": GROUP.get(group or "", None),
                    "pace": PACE.get(pace or "", None), "transport": TRANSPORT.get(transport or "", None),
                }})
    with tab_text:
        txt = st.text_area("Describe your Saturday", height=110, max_chars=MAX_INPUT,
                           placeholder="I'm in Pune near Koregaon Park, ₹1500, free after 3pm, want somewhere quiet with good coffee and books. Going with my partner, we'll take autos.")
        if st.button("Plan it ✨", type="primary", width="stretch", disabled=not txt.strip()):
            start_run({"text": txt})
    with tab_group:
        st.caption("Everyone's preferences in one table. The planner combines them (the lowest budget, the hours "
                   "everyone is free, everyone's diet, the most tired person's pace) and makes sure each person gets "
                   "a stop they'll like.")
        c1, c2, c3 = st.columns([2, 2, 1.4])
        g_city = c1.text_input("City", "Bangalore", key="g_city")
        g_area = c2.text_input("Neighbourhood (optional)", key="g_area", placeholder="e.g. Indiranagar, Bandra")
        g_day = c3.selectbox("Which Saturday", saturdays, key="g_day",
                             format_func=lambda d: d.strftime("%a %d %b") + (" (this one)" if d == sat else ""))
        rows = st.data_editor(
            GROUP_EXAMPLE, key="g_rows", num_rows="dynamic", hide_index=True, width="stretch",
            column_config={
                "name": st.column_config.TextColumn("Name", required=True, max_chars=30),
                "budget": st.column_config.NumberColumn("Budget ₹ (each)", min_value=0, max_value=20000, step=100, default=1500),
                "start": st.column_config.TimeColumn("Free from", format="HH:mm", step=1800, default=time(14, 0)),
                "end": st.column_config.TimeColumn("Free until", format="HH:mm", step=1800, default=time(21, 0)),
                "diet": st.column_config.SelectboxColumn("Diet", options=["none", "vegetarian", "vegan", "jain"], default="none"),
                "interests": st.column_config.TextColumn("Interests (comma-separated)", max_chars=80),
                "energy": st.column_config.SelectboxColumn("Energy", options=["low", "medium", "high"], default="medium"),
            },
        )
        g_transport = st.segmented_control("Getting around", list(TRANSPORT), default="🛺 Auto/cab", key="g_transport")
        raw = rows.to_dict("records") if hasattr(rows, "to_dict") else list(rows)
        members = grouping.clean_members(raw[:8])
        merged = grouping.merge(members)
        if merged["conflict"]:
            st.warning(merged["conflict"], icon="⏰")
        else:
            st.markdown("**How we'll combine everyone:**\n" + "\n".join(f"- {escape(n)}" for n in merged["notes"]))
        if st.button("Plan for the group ✨", type="primary", width="stretch", disabled=bool(merged["conflict"]), key="g_go"):
            ss.pick_day = g_day
            start_run({"group": {"members": members, "merged": merged,
                                 "base": {"city": g_city, "area": g_area or None, "transport": TRANSPORT.get(g_transport or "")}}})

# ----------------------------- layout -----------------------------
col_main, col_trace = st.columns([3, 2], gap="large")

with col_trace:
    st.markdown("#### 🧠 Agent trace")
    trace_slot = st.container()

# new run
if ss.pending:
    payload, ss.pending = ss.pending, None
    day = ss.pop("pick_day", None) or sat
    ss.ctx = ToolContext(saturday=day)
    if "group" in payload:
        ss.ctx.members, ss.ctx.group_notes = payload["group"]["members"], payload["group"]["merged"]["notes"]
    ss.conv = new_conversation(ss.ctx)
    ss.conv.append({"role": "user", "content": user_message(payload)})
    ss.trace, ss.outcome, ss.plans, ss.view = [], None, [], None
    key = cache_key(ss.conv[-1]["content"], day)
    hit = cache_get(key)
    if hit:
        ss.ctx, ss.conv, ss.outcome, ss.elapsed, ss.usage = hit["ctx"], hit["conv"], hit["outcome"], hit["elapsed"], hit.get("usage")
        ss.trace = ["♻️ <i>Same request as a recent run: replayed from cache, no LLM tokens used.</i>"] + hit["trace"]
        if ss.outcome["type"] == "plan":
            ss.plans, ss.view = [ss.outcome["plan"]], 0
        st.rerun()
    with col_main:
        st.info("🤖 The agent is working. Watch its steps on the right →")
    run_and_rerun(trace_slot, key)

# continue the conversation (clarification answer or refinement)
if ss.refine and ss.conv:
    msg, ss.refine = ss.refine, None
    ss.conv.append({"role": "user", "content": msg[:MAX_INPUT]})
    ss.trace.append(f"🙋 <b>you:</b> {escape(msg)}")
    ss.outcome = None
    with col_main:
        st.info(f"🤖 Working on: _{msg}_")
    run_and_rerun(trace_slot)

with trace_slot:
    if ss.trace:
        steps = sum(1 for line in ss.trace if line.startswith("🔧"))
        u = ss.get("usage") or {}
        bits = [f"{steps} tool calls"]
        if u.get("llm_calls"):
            bits.append(f"{u['llm_calls']} LLM calls")
        if u.get("prompt_tokens"):
            bits.append(f"{u['prompt_tokens'] + u.get('completion_tokens', 0):,} tokens")
        bits.append(f"{ss.elapsed:.1f}s")
        if u.get("model"):
            bits.append(f"`{u['model']}`")
        st.caption(" · ".join(bits))
        with st.container(height=560, border=True):
            for line in ss.trace:
                st.markdown(f'<div class="trace-line">{line}</div>', unsafe_allow_html=True)
    else:
        st.caption("Every tool call the agent makes shows up here, live: arguments, results, timing and data source.")

outcome = ss.outcome
with col_main:
    if outcome and outcome["type"] == "error":
        st.error(f"**Couldn't finish the plan.** {outcome['message']}", icon="🚧")
        if ss.conv and st.button("↻ Try again"):
            ss.refine = "Please try again."
            st.rerun()
    if outcome and outcome["type"] == "clarify":
        with st.container(border=True):
            st.markdown(f"#### ❓ {outcome['question']}")
            opts = outcome.get("options") or []
            if opts:
                for c, o in zip(st.columns(len(opts)), opts):
                    if c.button(o, width="stretch"):
                        ss.refine = o
                        st.rerun()
            with st.form("clarify", border=False):
                free = st.text_input("Or type your answer")
                if st.form_submit_button("Send") and free.strip():
                    ss.refine = free
                    st.rerun()

    if ss.plans:
        if len(ss.plans) > 1:
            labels = [f"v{i + 1}" for i in range(len(ss.plans))]
            pick = st.segmented_control("Plan versions", labels, default=labels[ss.view if ss.view is not None else -1], key=f"ver{len(ss.plans)}")
            if pick:
                ss.view = labels.index(pick)
        plan = ss.plans[ss.view if ss.view is not None else -1]
        with st.container(border=True):
            plan_view.render(plan, key=f"v{ss.view}")

        st.markdown("#### 💬 Refine this plan")
        rcols = st.columns(len(REFINE))
        for c, r in zip(rcols, REFINE):
            if c.button(r, width="stretch"):
                ss.refine = strip_icon(r)
                st.rerun()
        fb = st.feedback("thumbs", key=f"fb{len(ss.plans)}")
        if fb is not None:
            st.caption("Thanks! 🙏" if fb == 1 else "Thanks. Tell me what to change below 👇")
    elif not outcome:
        st.markdown(
            '<div class="empty"><div class="big">🗺️</div><p><b>Your Saturday will appear here.</b></p>'
            "<p>Pick an example above or fill in the form. You'll get a timed itinerary of real places, why each stop fits you, "
            "a route map, cost vs budget, trade-offs, a Plan B, and a calendar file to save it.</p></div>",
            unsafe_allow_html=True,
        )

if ss.plans or (outcome and outcome["type"] == "clarify"):
    if prompt := st.chat_input("Ask for a change… e.g. 'swap dinner for street food' or 'start at 5pm instead'"):
        ss.refine = prompt
        st.rerun()
