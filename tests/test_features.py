import base64
import json
import zlib

import httpx
import openai

from agent import loop, places
from agent.checklist import packing_list
from agent.config import Settings
from agent.geo import next_saturday
from agent.tools import ToolContext
from conftest import ScriptedModel
from ui import share_link
from ui.plan_view import safe_url

PLAN = {
    "title": "T", "items": [
        {"title": "Walk", "start": "16:00", "end": "18:00", "why_it_fits": "w", "est_cost_inr": 0,
         "place": {"id": "a", "name": "Park", "category": "park", "lat": 1, "lon": 2, "maps_url": "https://x"}},
        {"title": "Museum", "start": "18:30", "end": "19:30", "why_it_fits": "w", "est_cost_inr": 100,
         "place": {"id": "b", "name": "Museum", "category": "museum", "lat": 1, "lon": 2, "maps_url": "https://x"}},
    ],
    "totals": {"total_inr": 100, "span_min": 330, "travel_min": 10, "travel_inr": 0, "places_inr": 100},
    "prefs": {"transport": "auto", "group_type": "family", "constraints": []},
    "weather": {"blocks": {"afternoon": {"temp_c": 33, "rain_pct": 70, "sky": "rain"}, "evening": {"temp_c": 19, "rain_pct": 10, "sky": "clear"}},
                "air_quality": {"us_aqi_max_daytime": 180}},
    "route_geometry": [[1, 2]] * 500,
}


def test_share_link_roundtrip_and_slimming():
    token = share_link.encode(PLAN)
    assert token and len(token) < share_link.MAX_LEN
    back = share_link.decode(token)
    assert back["title"] == "T" and "route_geometry" not in back


def test_share_link_rejects_garbage_and_bombs():
    assert share_link.decode("not-a-token") is None
    bomb = base64.urlsafe_b64encode(zlib.compress(b"{" + b" " * 5_000_000 + b"}", 9)).decode()
    assert share_link.decode(bomb) is None
    no_items = base64.urlsafe_b64encode(zlib.compress(json.dumps({"x": 1}).encode())).decode()
    assert share_link.decode(no_items) is None


def test_safe_url_blocks_javascript():
    assert safe_url("javascript:alert(1)") is None
    assert safe_url("https://maps.google.com") == "https://maps.google.com"


def test_packing_list_rules():
    got = {x["item"] for x in packing_list(PLAN)}
    for expected in ("Umbrella or rain jacket", "Cap and sunscreen", "N95 mask", "Light jacket", "Mosquito repellent",
                     "Photo ID", "Power bank", "Snacks and wipes for the kids"):
        assert expected in got, expected


def test_interest_round_robin_covers_every_interest():
    cats = places.interests_to_categories(["music", "walks", "books"])
    assert "live_music" in cats and "park" in cats and "bookshop" in cats and len(cats) <= places.MAX_ACTIVITY_CATS


def test_model_fallback_on_rate_limit(offline, monkeypatch):
    ctx = ToolContext(saturday=next_saturday())
    scripted = ScriptedModel(lambda: ctx)
    seen = []

    def flaky(client, settings, messages, tools):
        seen.append(settings.model)
        if settings.model == "primary":
            resp = httpx.Response(429, request=httpx.Request("POST", "https://x"))
            raise openai.RateLimitError("rate limited", response=resp, body=None)
        return scripted(client, settings, messages, tools)

    monkeypatch.setattr(loop, "_call_model", flaky)
    msgs = loop.new_conversation(ctx)
    msgs.append({"role": "user", "content": "Bangalore"})
    events = []
    out = loop.run_agent(Settings("k", "https://api.groq.com/openai/v1", "primary", fallback_models=("backup",)), ctx, msgs, events.append)
    assert out["type"] == "plan" and out["model"] == "backup"
    assert seen[0] == "primary" and set(seen[1:]) == {"backup"}
    assert any(e["type"] == "recovered" and "switching to backup" in e["text"] for e in events)
    assert out["usage"]["llm_calls"] >= 3


def test_eval_harness_runs_with_scripted_model(offline, monkeypatch):
    from evals import run_evals

    holder = {}
    orig = ToolContext.__init__

    def init(self, *a, **k):
        orig(self, *a, **k)
        holder["m"] = ScriptedModel(lambda: self)

    monkeypatch.setattr(ToolContext, "__init__", init)
    monkeypatch.setattr(loop, "_call_model", lambda *a: holder["m"](*a))
    row = run_evals.run_one("brief", run_evals.SCENARIOS["brief"], Settings("k", "u", "m"))
    assert row["outcome"] == "plan" and row["checks"]["places_are_real"] and row["checks"]["within_window"]
