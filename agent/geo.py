"""Free, keyless data sources: Open-Meteo (geocoding + weather) and OpenStreetMap Overpass."""
from __future__ import annotations

import math
import threading
import time
from datetime import date, timedelta
from typing import Any

import httpx

from .config import USER_AGENT

HEADERS = {"User-Agent": USER_AGENT}
OVERPASS_ENDPOINTS = [
    ("https://overpass-api.de/api/interpreter", 5),
    ("https://overpass.kumi.systems/api/interpreter", 4),
]
NOMINATIM = "https://nominatim.openstreetmap.org/search"

# Old/alternate names the Open-Meteo geocoder doesn't know.
CITY_ALIASES = {
    "bangalore": "Bengaluru", "bombay": "Mumbai", "madras": "Chennai", "calcutta": "Kolkata",
    "gurgaon": "Gurugram", "poona": "Pune", "mysore": "Mysuru", "baroda": "Vadodara",
    "trivandrum": "Thiruvananthapuram", "cochin": "Kochi", "mangalore": "Mangaluru", "benares": "Varanasi",
}

_cache: dict[str, tuple[float, Any]] = {}
CACHE_TTL = 60 * 60


def _cached(key: str, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def next_saturday(today: date | None = None) -> date:
    today = today or date.today()
    return today + timedelta(days=(5 - today.weekday()) % 7)


def geocode(city: str) -> list[dict]:
    """Return up to 5 candidate places for a city name (best first)."""

    query = CITY_ALIASES.get(city.strip().lower(), city.strip())

    def fetch():
        r = httpx.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": query, "count": 5, "language": "en", "format": "json"},
            headers=HEADERS,
            timeout=8,
        )
        r.raise_for_status()
        out = []
        for g in r.json().get("results", []) or []:
            out.append(
                {
                    "name": g.get("name"),
                    "admin": g.get("admin1"),
                    "country": g.get("country"),
                    "country_code": g.get("country_code"),
                    "lat": g["latitude"],
                    "lon": g["longitude"],
                    "population": g.get("population") or 0,
                    "timezone": g.get("timezone") or "auto",
                }
            )
        out.sort(key=lambda g: -g["population"])
        if not any(g["population"] for g in out):
            out = _nominatim_city(query) or out
        return out

    return _cached(f"geo:{query.lower()}", fetch)


def _nominatim_city(city: str) -> list[dict]:
    try:
        rows = nominatim({"q": city, "featureType": "settlement", "limit": 3, "addressdetails": 1})
    except Exception:
        return []
    return [
        {
            "name": r.get("name") or city, "admin": (r.get("address") or {}).get("state"),
            "country": (r.get("address") or {}).get("country"), "country_code": (r.get("address") or {}).get("country_code"),
            "lat": float(r["lat"]), "lon": float(r["lon"]), "population": 1, "timezone": "auto",
        }
        for r in rows
    ]


def geocode_area(area: str, city: str) -> dict | None:
    """Resolve a neighbourhood inside a city, e.g. 'Indiranagar', 'Bengaluru'."""
    try:
        rows = nominatim({"q": f"{area}, {CITY_ALIASES.get(city.strip().lower(), city)}", "limit": 1})
    except Exception:
        return None
    if not rows:
        return None
    r = rows[0]
    return {"name": r.get("name") or area, "lat": float(r["lat"]), "lon": float(r["lon"])}


_nom_lock = threading.Lock()
_nom_last = 0.0


def nominatim(params: dict) -> list[dict]:
    """Nominatim search, serialised to <= 1 request/second per its usage policy."""

    def fetch():
        global _nom_last
        with _nom_lock:
            wait = 1.05 - (time.time() - _nom_last)
            if wait > 0:
                time.sleep(wait)
            try:
                r = httpx.get(NOMINATIM, params={"format": "jsonv2", **params}, headers=HEADERS, timeout=10)
            finally:
                _nom_last = time.time()
        r.raise_for_status()
        return r.json()

    return _cached("nom:" + repr(sorted(params.items())), fetch)


def saturday_weather(lat: float, lon: float, day: date) -> dict:
    def fetch():
        r = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "hourly": "temperature_2m,precipitation_probability,weather_code",
                "daily": "sunrise,sunset",
                "timezone": "auto",
                "start_date": day.isoformat(),
                "end_date": day.isoformat(),
            },
            headers=HEADERS,
            timeout=8,
        )
        r.raise_for_status()
        return r.json()

    return _cached(f"wx:{lat:.2f},{lon:.2f}:{day}", fetch)


_overpass_down_until = 0.0


def overpass(query: str) -> list[dict]:
    """Run an Overpass query against public mirrors; raise if all fail.

    Public Overpass servers are often overloaded, so after a failure we skip them for 5 minutes
    (circuit breaker) and callers fall back to Nominatim.
    """
    if time.time() < _overpass_down_until:
        raise RuntimeError("Overpass marked unavailable (recent failures)")

    def fetch():
        global _overpass_down_until
        last_err: Exception | None = None
        for url, timeout in OVERPASS_ENDPOINTS:
            try:
                r = httpx.post(url, data={"data": query}, headers=HEADERS, timeout=timeout)
                r.raise_for_status()
                return r.json().get("elements", [])  # raises on HTML error pages
            except Exception as e:  # try the next mirror
                last_err = e
        _overpass_down_until = time.time() + 300
        raise RuntimeError(f"All Overpass mirrors failed: {type(last_err).__name__}")

    return _cached(f"ovp:{hash(query)}", fetch)


def haversine_km(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lon - a_lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))
