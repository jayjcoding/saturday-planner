"""Shared fixtures: offline network stubs + a scripted fake LLM."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import geo, integrations, places, tools  # noqa: E402

BENGALURU = {"name": "Bengaluru", "admin": "Karnataka", "country": "India", "country_code": "IN",
             "lat": 12.9716, "lon": 77.5946, "population": 8_000_000, "timezone": "Asia/Kolkata"}


@pytest.fixture
def offline(monkeypatch):
    """No network: geocode knows Bengaluru only, OSM is 'down' (curated fallback is used), dry sunny weather."""
    def fake_geocode(city):
        return [BENGALURU] if city.strip().lower() in ("bangalore", "bengaluru") else []

    def fake_weather(lat, lon, day, tz=None):
        hours = [f"{day}T{h:02d}:00" for h in range(24)]
        return {"hourly": {"time": hours, "temperature_2m": [26] * 24, "precipitation_probability": [5] * 24, "weather_code": [1] * 24},
                "daily": {"sunrise": [f"{day}T06:30"], "sunset": [f"{day}T18:00"]}}

    def down(*a, **k):
        raise RuntimeError("offline")

    monkeypatch.setattr(geo, "geocode", fake_geocode)
    monkeypatch.setattr(geo, "geocode_area", lambda area, city: None)
    monkeypatch.setattr(geo, "saturday_weather", fake_weather)
    monkeypatch.setattr(places, "search_live", down)
    monkeypatch.setattr(integrations, "osrm_route", lambda pts: None)
    monkeypatch.setattr(integrations, "wikipedia_many", lambda stops: {})
    monkeypatch.setattr(integrations, "air_quality", lambda lat, lon, day: None)
    monkeypatch.setattr(tools, "_bridge", lambda: None)  # never start MCP_SERVERS from a test


def tool_call(i, name, args):
    return NS(id=f"call_{i}", function=NS(name=name, arguments=json.dumps(args)))


def reply(calls, content=None):
    return NS(choices=[NS(message=NS(content=content, tool_calls=calls))])


class ScriptedModel:
    """Plays a realistic agent: parse → search in parallel → validate → submit (bad first, then fixed)."""

    def __init__(self, ctx_getter, bad_first_submit=True):
        self.turn = 0
        self.ctx_getter = ctx_getter
        self.bad_first = bad_first_submit

    def __call__(self, client, settings, messages, tools):
        self.turn += 1
        ctx = self.ctx_getter()
        last_user = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        if self.turn == 1 and "Zorblaxia" in last_user:
            return reply([tool_call(1, "parse_preferences", {"city": "Zorblaxia"})])
        if ctx.prefs.get("city_not_found") and self.turn == 2:
            return reply([tool_call(2, "ask_clarifying_question", {"question": "Which city?", "options": ["Bangalore", "Mumbai"]})])
        step = self.turn if not ctx.prefs.get("city_not_found") else self.turn - 2
        if step == 1 or (ctx.prefs.get("city_not_found") and "Bangalore" in last_user):
            return reply([tool_call(10, "parse_preferences", {"city": "Bangalore", "budget": "2000", "available_time": "15:00-19:00",
                                                              "mood": "tired", "interests": ["walks"], "constraints": ["vegetarian"]})])
        if not ctx.places:
            return reply([tool_call(11, "get_weather", {"city": "Bangalore"}),
                          tool_call(12, "get_activity_options", {"city": "Bangalore", "interests": ["walks"]}),
                          tool_call(13, "get_food_options", {"city": "Bangalore"})], content="Searching in parallel.")
        parks = [p for p in ctx.places.values() if p["category"] == "park"]
        veg = [p for p in ctx.places.values() if p.get("veg") == "veg_only"]
        good = [
            {"place_id": parks[0]["id"], "title": "Slow walk", "start": "15:00", "end": "16:15", "description": "Stroll", "why_it_fits": "Calm for a tired mood"},
            {"place_id": veg[0]["id"], "title": "Early dinner", "start": "17:00", "end": "18:00", "description": "Dosa", "why_it_fits": "Pure veg"},
        ]
        bad = [dict(good[0], start="15:00", end="16:15"), dict(good[1], start="16:00", end="17:00")]  # overlaps
        if self.bad_first:
            self.bad_first = False
            return reply([tool_call(20, "submit_final_plan", {"title": "T", "summary": "S", "items": bad, "tradeoffs": ["x"], "plan_b": {"if": "rain", "then": "museum"}})])
        return reply([tool_call(21, "submit_final_plan", {"title": "Easy veg Saturday", "summary": "S", "items": good, "tradeoffs": ["x"], "plan_b": {"if": "rain", "then": "museum"}})])


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _no_rate_limit_state(monkeypatch):
    """Rate-limit cooldowns are process-wide; isolate tests and never really sleep."""
    from agent import loop as _loop

    _loop._cooldown.clear()
    monkeypatch.setattr(_loop, "_sleep", lambda s: None)
    yield
    _loop._cooldown.clear()
