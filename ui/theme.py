"""Light/dark toggle.

Streamlit has no Python API to switch themes. Its own menu (⋮ → Settings) saves the choice in localStorage as
"Light", "Dark" or "System", so the toggle writes the same value and reloads the page. The current session is
stashed server-side and restored after the reload, so the user keeps their plan.
"""
from __future__ import annotations

import json
import secrets
import time

import streamlit as st
import streamlit.components.v1 as components

MODES = {"☀️": "Light", "🌙": "Dark"}
_STASH_TTL = 120


def current() -> str:
    t = getattr(getattr(st.context, "theme", None), "type", None)
    return "Dark" if t == "dark" else "Light"


def is_dark() -> bool:
    return current() == "Dark"


def _picked():
    ss = st.session_state
    ss.theme_target = MODES.get(ss.get("theme_pick"))
    ss.theme_pick = None


def toggle(stash: dict, keys: tuple[str, ...]):
    """Render the toggle. `stash` is a server-wide dict used to carry the session across the reload."""
    ss = st.session_state
    st.segmented_control("Theme", list(MODES), key="theme_pick", label_visibility="collapsed", on_change=_picked,
                         format_func=lambda k: f"{k} {MODES[k]}", width="stretch",
                         help="Switch theme. Your plan is kept.")
    target = ss.pop("theme_target", None)
    if not target:
        return
    rid = secrets.token_urlsafe(8)
    now = time.time()
    for k in [k for k, v in stash.items() if now - v["t"] > _STASH_TTL]:
        stash.pop(k, None)
    stash[rid] = {"t": now, "state": {k: ss.get(k) for k in keys}}
    st.query_params["restore"] = rid
    components.html(
        "<script>setTimeout(function(){try{var w=window.parent;"
        f"w.localStorage.setItem('stActiveTheme-'+w.location.pathname+'-v2',{json.dumps(json.dumps(target))});"
        "w.location.reload();}catch(e){}},400);</script>",
        height=0,
    )


def restore(stash: dict):
    ss = st.session_state
    rid = st.query_params.get("restore")
    if not rid:
        return
    del st.query_params["restore"]
    snap = stash.pop(rid, None)
    if snap and time.time() - snap["t"] < _STASH_TTL:
        for k, v in snap["state"].items():
            ss[k] = v
