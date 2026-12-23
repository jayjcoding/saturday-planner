"""Free, keyless data sources: Open-Meteo (geocoding + weather), MET Norway (backup weather) and OpenStreetMap Overpass."""
from __future__ import annotations

import math
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .config import USER_AGENT

HEADERS = {"User-Agent": USER_AGENT}
OVERPASS_ENDPOINTS = [
    ("https://overpass-api.de/api/interpreter", 4),
    ("https://overpass.kumi.systems/api/interpreter", 3),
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


def _err_name(e: Exception | None) -> str:
    status = getattr(getattr(e, "response", None), "status_code", None)
    return f"{type(e).__name__}{f' {status}' if status else ''}" if e else "no response"


def saturday_weather(lat: float, lon: float, day: date, tz: str | None = None) -> dict:
    """Hourly forecast in Open-Meteo's shape, plus "source". Open-Meteo first (retried once: on shared hosting it can
    rate-limit the server's IP), then MET Norway. Raises only if both fail."""

    def fetch():
        last: Exception | None = None
        for attempt in range(2):
            try:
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
                return {**r.json(), "source": "Open-Meteo"}
            except Exception as e:
                last = e
                status = getattr(getattr(e, "response", None), "status_code", None)
                if status and status < 500 and status != 429:
                    break  # a 4xx other than rate limiting won't fix itself
                if attempt == 0:
                    _sleep(1.5)
        try:
            return met_norway_weather(lat, lon, day, tz)
        except Exception as e:
            raise RuntimeError(f"Open-Meteo: {_err_name(last)}; MET Norway: {_err_name(e)}") from e

    return _cached(f"wx:{lat:.2f},{lon:.2f}:{day}", fetch)


_sleep = time.sleep  # tests skip real waits


def _utc_offset(tz: str | None, lon: float, day: date) -> timedelta:
    try:
        if tz and tz != "auto":
            return ZoneInfo(tz).utcoffset(datetime(day.year, day.month, day.day, 12)) or timedelta(0)
    except Exception:
        pass
    return timedelta(hours=round(lon / 15 * 2) / 2)  # rough solar offset when the zone is unknown


def sun_times(lat: float, lon: float, day: date, offset: timedelta) -> tuple[str | None, str | None]:
    """Local sunrise/sunset (HH:MM) from the NOAA solar equations, accurate to a couple of minutes."""
    g = 2 * math.pi / 365 * (day.timetuple().tm_yday - 1)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    la = math.radians(lat)
    x = math.cos(math.radians(90.833)) / (math.cos(la) * math.cos(decl)) - math.tan(la) * math.tan(decl)
    if abs(x) > 1:
        return None, None  # polar day / night
    ha = math.degrees(math.acos(x))
    out = []
    for sign in (1, -1):
        minutes = (720 - 4 * (lon + sign * ha) - eqtime + offset.total_seconds() / 60) % 1440
        out.append(f"{int(minutes // 60):02d}:{int(minutes % 60):02d}")
    return out[0], out[1]


def _met_code(symbol: str) -> int:
    """MET Norway symbol_code -> the WMO weather code Open-Meteo uses."""
    s = symbol.split("_")[0]
    if "thunder" in s:
        return 95
    if "snow" in s or "sleet" in s:
        return 71
    if "showers" in s:
        return 80
    if "rain" in s:
        return 61
    return {"clearsky": 0, "fair": 1, "partlycloudy": 2, "cloudy": 3, "fog": 45}.get(s, 3)


def _met_rain_pct(symbol: str, mm: float, prob: float | None) -> int:
    """MET gives a probability only for some regions; otherwise estimate it from the symbol and forecast amount."""
    if prob is not None:
        return round(prob)
    s = symbol.split("_")[0]
    if "thunder" in s or s.startswith("heavy"):
        return 85
    if any(w in s for w in ("rain", "sleet", "snow")):
        return 40 if s.startswith("light") else 70
    return 40 if mm > 0.5 else 20 if mm > 0 else 5


def met_norway_weather(lat: float, lon: float, day: date, tz: str | None = None) -> dict:
    """MET Norway Locationforecast (global, keyless; needs an identifying User-Agent), reshaped to Open-Meteo's format.
    Near days are hourly; a few days out it gives 6-hour blocks, which are spread over their hours."""
    r = httpx.get("https://api.met.no/weatherapi/locationforecast/2.0/complete",
                  params={"lat": round(lat, 4), "lon": round(lon, 4)}, headers=HEADERS, timeout=8)
    r.raise_for_status()
    offset = _utc_offset(tz, lon, day)
    pts = []
    for t in r.json()["properties"]["timeseries"]:
        when = datetime.fromisoformat(t["time"].replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None) + offset
        d = t.get("data") or {}
        temp = ((d.get("instant") or {}).get("details") or {}).get("air_temperature")
        block = next(((h, d[k]) for h, k in ((1, "next_1_hours"), (6, "next_6_hours")) if d.get(k)), None)
        pts.append((when, temp, block))
    hours: dict[int, tuple[float, int, int]] = {}
    for i, (when, temp, block) in enumerate(pts):
        if block is None or temp is None:
            continue
        n, b = block
        sym = (b.get("summary") or {}).get("symbol_code", "")
        det = b.get("details") or {}
        rain = _met_rain_pct(sym, det.get("precipitation_amount") or 0, det.get("probability_of_precipitation"))
        nxt = pts[i + 1] if i + 1 < len(pts) else None
        for h in range(n):
            at = when + timedelta(hours=h)
            if at.date() != day or at.hour in hours:
                continue
            tt = temp
            if nxt and nxt[1] is not None:
                span = max((nxt[0] - when).total_seconds() / 3600, 1)
                tt = temp + (nxt[1] - temp) * min(h / span, 1)
            hours[at.hour] = (round(tt, 1), rain, _met_code(sym))
    if not hours:
        raise ValueError("MET Norway has no forecast for that day")
    sunrise, sunset = sun_times(lat, lon, day, offset)
    hs = sorted(hours)
    return {
        "hourly": {
            "time": [f"{day.isoformat()}T{h:02d}:00" for h in hs],
            "temperature_2m": [hours[h][0] for h in hs],
            "precipitation_probability": [hours[h][1] for h in hs],
            "weather_code": [hours[h][2] for h in hs],
        },
        "daily": {"sunrise": [f"{day.isoformat()}T{sunrise}" if sunrise else ""], "sunset": [f"{day.isoformat()}T{sunset}" if sunset else ""]},
        "source": "MET Norway",
    }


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
