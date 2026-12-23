"""Weather: Open-Meteo first, MET Norway when it fails, honest message when both do."""
from datetime import date, timedelta

import httpx
import pytest

from agent import geo, tools
from agent.tools import ToolContext

DAY = date(2026, 12, 26)
BLR = {"name": "Bengaluru", "lat": 12.97, "lon": 77.59, "country": "India", "timezone": "Asia/Kolkata"}


def _met_payload():
    """Two 6-hour blocks covering the Saturday afternoon/evening in IST (UTC+5:30)."""
    def pt(t, temp, sym, mm):
        return {"time": t, "data": {"instant": {"details": {"air_temperature": temp}},
                                    "next_6_hours": {"summary": {"symbol_code": sym}, "details": {"precipitation_amount": mm}}}}
    return {"properties": {"timeseries": [
        pt("2026-12-26T06:00:00Z", 27.0, "fair_day", 0.0),       # 11:30-17:30 IST
        pt("2026-12-26T12:00:00Z", 24.0, "rainshowers_day", 3.0),  # 17:30-23:30 IST
        pt("2026-12-26T18:00:00Z", 20.0, "clearsky_night", 0.0),
    ]}}


class _Resp:
    def __init__(self, status, payload=None, url="https://x"):
        self.status_code, self._payload = status, payload
        self._req = httpx.Request("GET", url)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=self._req, response=httpx.Response(self.status_code, request=self._req))

    def json(self):
        return self._payload


@pytest.fixture
def fake_http(monkeypatch):
    calls = []
    state = {"open_meteo": 429, "met": 200}

    def get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        if "open-meteo" in url:
            return _Resp(state["open_meteo"], {"hourly": {}, "daily": {}})
        return _Resp(state["met"], _met_payload())

    monkeypatch.setattr(geo.httpx, "get", get)
    monkeypatch.setattr(geo, "_sleep", lambda s: None)
    geo._cache.clear()
    yield calls, state
    geo._cache.clear()


def test_rate_limited_open_meteo_is_retried_then_met_norway_is_used(fake_http):
    calls, _ = fake_http
    data = geo.saturday_weather(BLR["lat"], BLR["lon"], DAY, tz=BLR["timezone"])
    assert data["source"] == "MET Norway"
    assert sum("open-meteo" in u for u in calls) == 2 and "api.met.no" in calls[-1]
    hourly = dict(zip(data["hourly"]["time"], zip(data["hourly"]["precipitation_probability"], data["hourly"]["weather_code"])))
    assert hourly["2026-12-26T14:00"] == (5, 1)    # fair, dry
    assert hourly["2026-12-26T19:00"] == (70, 80)  # showers -> rain chance estimated, WMO showers code
    assert data["daily"]["sunset"][0].endswith(("17:59", "18:00", "18:01"))


def test_get_weather_says_which_source_it_used(fake_http, monkeypatch):
    monkeypatch.setattr(tools.integrations, "air_quality", lambda *a: None)
    ctx = ToolContext(saturday=DAY)
    ctx.city_geo = BLR
    out = tools.get_weather(ctx, {})
    assert out["result"]["available"] and out["result"]["source"] == "MET Norway"
    assert "via MET Norway (backup)" in out["summary"] and "estimated" in out["result"]["note"]


def test_both_down_reports_why_and_continues(fake_http, monkeypatch):
    _, state = fake_http
    state["met"] = 503
    ctx = ToolContext(saturday=DAY)
    ctx.city_geo = BLR
    out = tools.get_weather(ctx, {})
    assert out["result"]["available"] is False
    assert "Open-Meteo: HTTPStatusError 429" in out["summary"] and "MET Norway: HTTPStatusError 503" in out["summary"]


def test_a_4xx_other_than_429_is_not_retried(fake_http):
    calls, state = fake_http
    state["open_meteo"] = 400
    geo.saturday_weather(BLR["lat"], BLR["lon"], DAY, tz=BLR["timezone"])
    assert sum("open-meteo" in u for u in calls) == 1


def test_sun_times_match_published_values():
    assert geo.sun_times(12.97, 77.59, DAY, timedelta(hours=5, minutes=30)) == ("06:38", "18:00")  # Bengaluru
    assert geo.sun_times(28.61, 77.21, DAY, timedelta(hours=5, minutes=30)) == ("07:11", "17:31")  # Delhi
    assert geo.sun_times(78.2, 15.6, DAY, timedelta(hours=1)) == (None, None)  # polar night, Svalbard
