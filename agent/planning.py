"""Deterministic plan maths: opening hours, travel legs, cost totals, validation."""
from __future__ import annotations

import re

from . import geo

DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
SAT = 5
ROAD_FACTOR = 1.3      # straight-line -> road distance
CITY_KMPH = 18         # Saturday city traffic
MAX_LEG_MIN = 45
MIN_STOP_MIN = 15  # a stop at a real place shorter than this isn't a realistic suggestion


def to_min(hhmm: str) -> int:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", hhmm or "")
    if not m:
        raise ValueError(f"bad time '{hhmm}', expected HH:MM")
    return int(m.group(1)) * 60 + int(m.group(2))


def fmt(mins: int) -> str:
    mins %= 24 * 60
    return f"{mins // 60:02d}:{mins % 60:02d}"


# ---------- opening hours (subset of the OSM syntax, Saturday only) ----------

def _day_spec_has_saturday(spec: str) -> bool:
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            if a in DAYS and b in DAYS:
                ia, ib = DAYS.index(a), DAYS.index(b)
                if (ia <= SAT <= ib) if ia <= ib else (SAT >= ia or SAT <= ib):
                    return True
        elif part == "Sa":
            return True
    return False


# Rules are separated by ";" and, in OSM's "additional rule" form, by "," before the next day list:
# "Tu-Fr 10:00-18:00, Sa-Su 10:00-20:00, PH closed". A comma inside a day list ("Mo-Su,PH 08:00-22:00") or a time
# list ("10:00-13:00,14:00-18:00") is not a rule break: only split after a time, "+", "off" or "closed".
_NEXT_DAYS = r"(?=(?:Mo|Tu|We|Th|Fr|Sa|Su|PH|SH)\b)"
RULE_SPLIT = re.compile(rf";|(?<=[\d+]),\s*{_NEXT_DAYS}|(?<=off),\s*{_NEXT_DAYS}|(?<=closed),\s*{_NEXT_DAYS}", re.I)


def saturday_hours(oh: str | None) -> list[tuple[int, int]] | None:
    """Open intervals (minutes) on a Saturday, [] if closed, None if unknown/unparseable."""
    if not oh:
        return None
    oh = oh.strip()
    if oh == "24/7":
        return [(0, 1440)]
    result = None
    saw_day_rule = False
    sat_unreadable = False  # a rule covers Saturday but its times aren't in a format we read
    for rule in RULE_SPLIT.split(oh):
        rule = rule.strip()
        if not rule:
            continue
        # day list, e.g. "Mo-Fr", "Sa,Su", "Mo-Su,PH" (PH/SH = public/school holidays, not weekdays)
        m = re.match(r"^((?:(?:Mo|Tu|We|Th|Fr|Sa|Su|PH|SH)(?:-(?:Mo|Tu|We|Th|Fr|Sa|Su))?\s*,?\s*)+)\s*(.*)$", rule)
        if m and re.search(r"Mo|Tu|We|Th|Fr|Sa|Su", m.group(1)):
            days, times = m.group(1).strip().rstrip(","), m.group(2).strip()
            saw_day_rule = True
            if not _day_spec_has_saturday(days):
                continue
        elif m:
            continue  # holiday-only rule, e.g. "PH off"
        elif re.match(r"^\d", rule):
            times = rule
        else:
            continue  # sunrise-sunset, comments, etc.
        if times.lower() in ("off", "closed"):
            result = []
            continue
        spans = []
        for t in times.split(","):
            tm = re.match(r"^\s*(\d{1,2}:\d{2})\s*(?:-\s*(\d{1,2}:\d{2}))?\+?\s*$", t)
            if not tm or (tm.group(2) is None and not t.strip().endswith("+")):
                spans = None
                break
            s_, e_ = to_min(tm.group(1)), to_min(tm.group(2)) if tm.group(2) else 1440  # "11:00+" = open-ended
            spans.append((s_, e_ if e_ > s_ else 1440))
        if spans is None:
            sat_unreadable = True
        else:
            result, sat_unreadable = spans, False
    if result is None and sat_unreadable:
        return None  # unknown, not closed: the plan gets a "check the hours" warning instead of a rejection
    if result is None and saw_day_rule:
        return []  # day-specific rules exist but none covers Saturday -> closed
    return result


def is_open(oh: str | None, start: int, end: int) -> bool | None:
    hours = saturday_hours(oh)
    if hours is None:
        return None
    return any(s <= start and end <= e for s, e in hours)


# ---------- cost & travel ----------

PACE_MAX_STOPS = {"relaxed": 3, "balanced": 4, "packed": 6}


def travel_leg(a: dict, b: dict, transport: str = "auto") -> dict:
    """transport: auto (auto/cab, default) | public (metro/bus) | own (own car/bike) | walk (walk when reasonable)."""
    km = geo.haversine_km(a["lat"], a["lon"], b["lat"], b["lon"]) * ROAD_FACTOR
    walk_limit = 2.5 if transport == "walk" else 1.0
    if km < walk_limit:
        return {"km": round(km, 1), "mode": "walk", "minutes": max(3, round(km * 13)), "cost_inr": 0}
    if transport == "public":
        return {"km": round(km, 1), "mode": "metro/bus", "minutes": round(km / 14 * 60) + 10, "cost_inr": int(min(60, 20 + 2 * km))}
    if transport == "own":
        return {"km": round(km, 1), "mode": "drive", "minutes": round(km / 20 * 60) + 8, "cost_inr": int(6 * km + 40)}
    minutes = round(km / CITY_KMPH * 60) + 5
    if km <= 10:
        return {"km": round(km, 1), "mode": "auto", "minutes": minutes, "cost_inr": int(max(30, 15 * km))}
    return {"km": round(km, 1), "mode": "cab", "minutes": minutes, "cost_inr": int(100 + 18 * km)}


def estimate(items: list[dict], places: dict[str, dict], group_size: int = 1, budget: int | None = None, transport: str = "auto") -> dict:
    rows, legs = [], []
    spend = travel_cost = travel_min = 0
    prev = None
    for it in items:
        p = places.get(it.get("place_id") or "")
        cost = (p["est_cost_inr"] * group_size) if p else 0
        spend += cost
        rows.append({"title": it.get("title"), "place": p["name"] if p else None, "cost_inr": cost})
        if p and prev:
            leg = travel_leg(prev, p, transport)
            # an auto/cab/car is shared by up to 3 people; metro/bus tickets are per person
            leg["cost_inr"] *= group_size if leg["mode"] == "metro/bus" else max(1, -(-group_size // 3))
            legs.append({"from": prev["name"], "to": p["name"], **leg})
            travel_cost += leg["cost_inr"]
            travel_min += leg["minutes"]
        if p:
            prev = p
    span = 0
    try:
        span = to_min(items[-1]["end"]) - to_min(items[0]["start"]) if items else 0
    except ValueError:
        pass
    total = spend + travel_cost
    out = {
        "items": rows,
        "legs": legs,
        "totals": {
            "places_inr": spend,
            "travel_inr": travel_cost,
            "total_inr": total,
            "travel_min": travel_min,
            "span_min": span,
        },
        "note": "Costs are per-category estimates (OSM has no prices); travel assumes ~18 km/h city traffic.",
    }
    if budget is not None:
        out["budget_inr"] = budget
        out["budget_left_inr"] = budget - total
    return out


# ---------- validation ----------

def validate(items: list[dict], places: dict[str, dict], prefs: dict, weather_hourly: dict[int, dict] | None, aqi: dict | None = None) -> dict:
    fails: list[str] = []
    warns: list[str] = []
    cons = set(prefs.get("constraints") or [])
    transport = prefs.get("transport", "auto")
    if not items:
        return {"ok": False, "fails": ["Plan has no items."], "warnings": []}

    # times
    try:
        times = [(to_min(i["start"]), to_min(i["end"])) for i in items]
    except (ValueError, KeyError) as e:
        return {"ok": False, "fails": [f"Invalid time format: {e}"], "warnings": []}
    for idx, (s, e) in enumerate(times):
        if e <= s:
            fails.append(f"'{items[idx].get('title')}' ends before it starts.")
        if idx and s < times[idx - 1][1]:
            fails.append(f"'{items[idx].get('title')}' overlaps the previous item.")

    win_start = to_min(prefs["start_time"])
    win_end = win_start + prefs["available_minutes"]
    if times[0][0] < win_start - 15:
        fails.append(f"Plan starts at {items[0]['start']} but the user is free from {prefs['start_time']}.")
    if times[-1][1] > win_end + 15:
        fails.append(f"Plan ends at {items[-1]['end']}, past the available window ending {fmt(win_end)}.")

    # places + travel gaps
    prev_p, prev_end = None, None
    activity_count = 0
    for it, (s, e) in zip(items, times):
        pid = it.get("place_id")
        p = places.get(pid) if pid else None
        if pid and not p:
            fails.append(f"Unknown place_id '{pid}'. Only use ids returned by the search tools.")
            continue
        if not p:
            continue
        activity_count += 1
        if 0 < e - s < MIN_STOP_MIN:
            fails.append(f"'{it.get('title')}' is only {e - s} min. Give each stop at least {MIN_STOP_MIN} minutes or drop it.")
        if prev_p:
            leg = travel_leg(prev_p, p, transport)
            gap = s - prev_end
            if leg["minutes"] > MAX_LEG_MIN:
                fails.append(f"{prev_p['name']} -> {p['name']} is {leg['km']} km (~{leg['minutes']} min). Too far; pick something closer.")
            elif 0 <= gap and gap + 5 < leg["minutes"]:
                fails.append(f"Only {gap} min between {prev_p['name']} and {p['name']} but travel takes ~{leg['minutes']} min ({leg['mode']}).")
        open_ = is_open(p.get("opening_hours"), s, e)
        if open_ is False:
            fails.append(f"{p['name']} is not open {fmt(s)}-{fmt(e)} on Saturday (hours: {p['opening_hours']}).")
        elif open_ is None and p["category"] not in ("park", "nature"):
            warns.append(f"Opening hours for {p['name']} unknown; suggest the user checks before going.")
        if "vegetarian" in cons or "vegan" in cons:
            veg = p.get("veg")
            if veg == "meat_focused":
                fails.append(f"{p['name']} is meat-focused ({p.get('cuisine')}); user is vegetarian.")
            elif veg in ("unknown", "likely_veg_options"):
                warns.append(f"Veg menu at {p['name']} is not verified in OSM ({veg}).")
        if "avoid_crowds" in cons and p.get("crowd") == "high":
            fails.append(f"{p['name']} ({p['category']}) is typically crowded; user wants to avoid crowds.")
        if "no_alcohol" in cons and p.get("serves_alcohol"):
            fails.append(f"{p['name']} is a bar/pub; user asked for no alcohol.")
        if weather_hourly and p.get("outdoor"):
            rain = max((weather_hourly.get(h, {}).get("rain_pct", 0) for h in range(s // 60, max(s // 60 + 1, e // 60))), default=0)
            if rain >= 60:
                warns.append(f"{rain}% chance of rain during {p['name']} (outdoor). Mention an indoor Plan B.")
        if aqi and p.get("outdoor"):
            val = max((aqi.get("hourly", {}).get(h, 0) for h in range(s // 60, max(s // 60 + 1, e // 60))), default=0) if aqi.get("kind") == "forecast" else (aqi.get("current") or 0)
            if val > 150:
                warns.append(f"Air quality is poor (US AQI ~{val}) for outdoor time at {p['name']}. Keep it short or swap indoors.")
        prev_p, prev_end = p, e

    # budget
    est = estimate(items, places, prefs.get("group_size", 1), prefs.get("budget_inr"), transport)
    total, budget = est["totals"]["total_inr"], prefs.get("budget_inr")
    if budget is not None:
        if total > budget * 1.25:
            fails.append(f"Estimated ₹{total} is well over the ₹{budget} budget.")
        elif total > budget:
            warns.append(f"Estimated ₹{total} is slightly over the ₹{budget} budget. Explain the trade-off.")

    # pace & energy
    max_stops = PACE_MAX_STOPS.get(prefs.get("pace") or "", 4 if prefs.get("energy") == "low" else 6)
    if activity_count > max_stops:
        warns.append(f"{activity_count} stops is a lot for a {prefs.get('pace') or 'low-energy'} day (aim for ≤ {max_stops}).")
    if prefs.get("energy") == "low":
        if est["totals"]["travel_min"] > 60:
            warns.append("User is low on energy; over an hour of travel in total.")

    return {"ok": not fails, "fails": fails, "warnings": warns, "totals": est["totals"]}
