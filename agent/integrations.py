"""Optional, free integrations. Every function degrades to None/[] on failure; none of them block a plan.

- OSRM (router.project-osrm.org): real road route, distances, durations, geometry for the map
- Wikipedia REST: short blurb + photo for notable places (via OSM wikipedia/wikidata tags)
- Open-Meteo Air Quality: US AQI (forecast ~4 days ahead, else current)
- Tavily (optional key): web search for events happening on the day
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import quote

import httpx

from .geo import HEADERS, _cached

# OSRM gives free-flow driving times; Indian city traffic on a Saturday is much slower.
TRAFFIC_FACTOR = 1.7


def osrm_route(points: list[tuple[float, float]]) -> dict | None:
    """points: [(lat, lon), ...] -> {legs: [{km, minutes}], geometry: [[lon, lat], ...]}"""
    if len(points) < 2:
        return None
    coords = ";".join(f"{lon:.5f},{lat:.5f}" for lat, lon in points)

    def fetch():
        r = httpx.get(
            f"https://router.project-osrm.org/route/v1/driving/{coords}",
            params={"overview": "full", "geometries": "geojson"},
            headers=HEADERS,
            timeout=6,
        )
        r.raise_for_status()
        d = r.json()
        if d.get("code") != "Ok":
            raise RuntimeError(d.get("code"))
        route = d["routes"][0]
        return {
            "legs": [{"km": round(l["distance"] / 1000, 1), "minutes": round(l["duration"] / 60 * TRAFFIC_FACTOR)} for l in route["legs"]],
            "geometry": route["geometry"]["coordinates"],
        }

    try:
        return _cached(f"osrm:{coords}", fetch)
    except Exception:
        return None


def wikipedia_summary(wikipedia_tag: str | None, wikidata_id: str | None = None) -> dict | None:
    """OSM `wikipedia` tag looks like 'en:Cubbon Park'. Falls back to resolving a Wikidata id."""

    def fetch():
        lang, title = "en", None
        if wikipedia_tag and ":" in wikipedia_tag:
            lang, title = wikipedia_tag.split(":", 1)
        elif wikidata_id:
            r = httpx.get(
                "https://www.wikidata.org/w/api.php",
                params={"action": "wbgetentities", "ids": wikidata_id, "props": "sitelinks", "sitefilter": "enwiki", "format": "json"},
                headers=HEADERS,
                timeout=5,
            )
            title = (((r.json().get("entities") or {}).get(wikidata_id) or {}).get("sitelinks") or {}).get("enwiki", {}).get("title")
        if not title:
            return None
        r = httpx.get(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'))}", headers=HEADERS, timeout=5)
        if r.status_code != 200:
            return None
        d = r.json()
        extract = d.get("extract") or ""
        return {
            "extract": extract[:320] + ("…" if len(extract) > 320 else ""),
            "image": (d.get("thumbnail") or {}).get("source"),
            "url": ((d.get("content_urls") or {}).get("desktop") or {}).get("page"),
        }

    try:
        return _cached(f"wiki:{wikipedia_tag}:{wikidata_id}", fetch)
    except Exception:
        return None


def wikipedia_many(places: list[dict]) -> dict[str, dict]:
    todo = [p for p in places if p.get("wikipedia") or p.get("wikidata")]
    if not todo:
        return {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        res = list(pool.map(lambda p: wikipedia_summary(p.get("wikipedia"), p.get("wikidata")), todo))
    return {p["id"]: r for p, r in zip(todo, res) if r}


def air_quality(lat: float, lon: float, day: date) -> dict | None:
    """-> {"hourly": {hour: aqi}, "kind": "forecast"} or {"current": aqi, "kind": "current"}"""

    def fetch():
        r = httpx.get(
            "https://air-quality-api.open-meteo.com/v1/air-quality",
            params={"latitude": lat, "longitude": lon, "hourly": "us_aqi", "current": "us_aqi", "timezone": "auto",
                    "start_date": day.isoformat(), "end_date": day.isoformat()},
            headers=HEADERS,
            timeout=6,
        )
        r.raise_for_status()
        d = r.json()
        hourly = {int(t[11:13]): v for t, v in zip(d.get("hourly", {}).get("time", []), d.get("hourly", {}).get("us_aqi", [])) if v is not None}
        if hourly:
            return {"kind": "forecast", "hourly": hourly}
        cur = (d.get("current") or {}).get("us_aqi")
        return {"kind": "current", "current": cur} if cur is not None else None

    for attempt in range(2):  # retried once: Open-Meteo can briefly rate-limit a shared server IP
        try:
            return _cached(f"aq:{lat:.2f},{lon:.2f}:{day}", fetch)
        except Exception:
            if attempt == 0:
                time.sleep(1)
    return None


def aqi_label(aqi: float | None) -> str:
    if aqi is None:
        return "unknown"
    for limit, label in ((50, "good"), (100, "moderate"), (150, "unhealthy for sensitive groups"), (200, "unhealthy"), (300, "very unhealthy")):
        if aqi <= limit:
            return label
    return "hazardous"


def tavily_events(api_key: str, city: str, day: date, interests: list[str]) -> list[dict]:
    """Web search for events on the day. Raises on failure so the tool can report it."""
    q = f"events in {city} on {day:%A %d %B %Y} {' '.join(interests[:3])} concerts workshops shows".strip()
    r = httpx.post(
        "https://api.tavily.com/search",
        json={"query": q, "max_results": 6, "search_depth": "basic", "topic": "general"},
        headers={"Authorization": f"Bearer {api_key}", **HEADERS},
        timeout=12,
    )
    r.raise_for_status()
    out = []
    for x in r.json().get("results", []):
        out.append({"title": x.get("title", "")[:120], "url": x.get("url"), "snippet": (x.get("content") or "")[:240]})
    return out


def google_maps_route_url(points: list[tuple[float, float]]) -> str | None:
    if not points:
        return None
    if len(points) == 1:
        lat, lon = points[0]
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
    fmt = lambda p: f"{p[0]},{p[1]}"  # noqa: E731
    url = f"https://www.google.com/maps/dir/?api=1&origin={fmt(points[0])}&destination={fmt(points[-1])}&travelmode=driving"
    if len(points) > 2:
        url += "&waypoints=" + quote("|".join(fmt(p) for p in points[1:-1]))
    return url
