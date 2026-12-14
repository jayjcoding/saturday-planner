"""The ❓ Help dialog: how to use the app, how to run it yourself, and troubleshooting."""
from __future__ import annotations

import streamlit as st


@st.dialog("❓ Help", width="large")
def show_help():
    use, run, keys, faq = st.tabs(["🧭 Using the app", "💻 Run it yourself", "🔑 API keys", "🩹 Troubleshooting"])
    with use:
        st.markdown(
            """
**1. Tell it about your Saturday.** Pick a preset, hit 🎲 *Surprise me*, fill the **Quick form**, or just
**Describe it** in your own words ("Pune, ₹1500, free after 3pm, quiet coffee and books").

**2. Watch the agent work.** The **🧠 Agent trace** on the right shows every tool call live: parsing
your request, weather, place search, cost and the validation checks.

**3. Answer a question if it asks one.** If something important is missing or unclear (say, an unknown city), it
asks one quick question with buttons.

**4. Read the plan.** Each stop has times, the travel leg, the cost and a 💡 *why it fits you*. Below that are
trade-offs, a ☔ Plan B, where the money goes and 🎒 what to carry. The **🗺️ Map** tab shows the route.

**5. Tweak it.** Use the refine buttons (💸 cheaper, 🐢 more relaxed, 🌧️ rain-proof…) or type in the chat box
at the bottom ("swap dinner for something near the lake"). Every version is kept, so you can flip between them.

**6. Take it with you.** **📤 Share & export** has a calendar file (.ics), Markdown, WhatsApp and a
🔗 share link that opens a read-only copy of the plan.
"""
        )
    with run:
        st.markdown("**Locally (Python 3.11+):**")
        st.code(
            """git clone <repo-url> saturday-planner && cd saturday-planner
make setup        # creates .venv and installs requirements
make secrets      # creates .streamlit/secrets.toml, then put your key in it
make run          # http://localhost:8501""",
            language="bash",
        )
        st.markdown("**Without make:**")
        st.code(
            """python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # add LLM_API_KEY
streamlit run app.py""",
            language="bash",
        )
        st.markdown("**Docker:**")
        st.code("docker build -t saturday-planner .\ndocker run -p 8501:8501 -e LLM_API_KEY=gsk_... saturday-planner", language="bash")
        st.markdown(
            "**Streamlit Community Cloud (free):** push the repo to GitHub → [share.streamlit.io](https://share.streamlit.io) → "
            "*Create app* → main file `app.py` → **Advanced settings → Secrets** → paste `LLM_API_KEY = \"gsk_...\"`."
        )
        st.markdown("**Tests & evals:** `make test` (offline, no key) · `make eval` (real model, writes `evals/results.md`).")
    with keys:
        st.markdown(
            """
The app works with **any OpenAI-compatible provider**. The free default is **Groq**:

1. Sign up at [console.groq.com](https://console.groq.com) (free, no card).
2. **API Keys → Create API key** and copy the `gsk_…` key.
3. Either paste it in the sidebar under **🔑 Use your own API key** (it stays in this browser session only), or set it
   on the server as `LLM_API_KEY` in `.streamlit/secrets.toml` or in the Streamlit Cloud secrets.

| Setting | Default |
|---|---|
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` |
| `LLM_MODEL` | `openai/gpt-oss-120b` |
| `LLM_FALLBACK_MODELS` | smaller Groq models, used automatically if the main one is rate-limited |
| `TAVILY_API_KEY` | optional, adds live events ([tavily.com](https://tavily.com), free tier) |

**OpenRouter:** base URL `https://openrouter.ai/api/v1`, any tool-calling model.
Everything else (maps, weather, air quality, routes, Wikipedia) is free and needs no key.
"""
        )
    with faq:
        st.markdown(
            """
- **"No LLM key configured"**: add a key in the sidebar or in `secrets.toml` (see 🔑 API keys).
- **"The demo is busy"**: the shared free quota is used up for now. Wait a few minutes or use your own key.
- **Rate-limit warnings in the trace**: normal on the free tier. The agent switches to a fallback model by itself.
- **It asked me a question instead of planning**: your city or time window was unclear. Answer it and it carries on.
- **A place looks wrong or closed**: data comes from OpenStreetMap, which volunteers keep up to date. Opening hours
  are checked when OSM has them; it's still worth a quick call before you go.
- **Slow place search**: the public OpenStreetMap servers are sometimes overloaded. The app falls back to Nominatim
  and then to a curated list, so expect up to ~20 s.
- **Map is blank**: the basemap loads from CARTO. Check that your network allows it; the route still draws.
- **Light / dark mode**: use the ☀️ / 🌙 toggle at the top of the sidebar (your plan is kept), or ⋮ → *Settings* → *Theme* for "system".
"""
        )
