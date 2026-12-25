"""Group planning (prototype): merge several people's preferences into one request, and check the plan is fair.

Merge rules, all deterministic (no LLM):
- budget: the lowest per-person budget, so nobody is asked to spend more than they said;
- time: the window when everyone is free; under MIN_OVERLAP minutes is a conflict, so no plan is attempted;
- diet and other constraints: everyone's together (one vegetarian makes the food stops vegetarian);
- interests: shared ones first, and every person's first interest is kept so nobody is left out;
- energy: the lowest wins (a tired friend sets the pace).
Fairness check (used by validate_plan / submit_final_plan): every person needs at least one stop tagged as theirs.
"""
from __future__ import annotations

import re
from collections import Counter

from .places import INTEREST_MAP
from .planning import fmt, to_min

MIN_OVERLAP = 60
MAX_INTERESTS = 6
ENERGY = {"low": 0, "medium": 1, "high": 2}
DIETS = {"vegetarian", "vegan", "jain"}


def _norm(name: str) -> str:
    return " ".join(str(name).split()).casefold()


def _list(value) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    elif not isinstance(value, (list, tuple)):  # None, NaN from an empty table cell
        return []
    return [str(v).strip().lower() for v in value if str(v).strip() and str(v).strip().lower() not in ("nan", "none")]


def _int(v) -> int:
    try:
        return max(0, int(float(v)))
    except (TypeError, ValueError):  # None, NaN, junk
        return 0


def _time(v, default: str) -> str:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(v or "").strip()[:5])
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return default
    return f"{int(m[1]):02d}:{m[2]}"


def clean_members(rows: list[dict]) -> list[dict]:
    """Rows from the UI (or an API) -> members with a name, budget, window, constraints, interests and energy.
    Rows without a name are dropped; duplicate names get a number; missing times mean free 10:00-22:00."""
    out, seen = [], Counter()
    for r in rows:
        name = " ".join(str(r.get("name") or "").split())[:30]
        if not name or name.lower() in ("nan", "none"):
            continue
        seen[_norm(name)] += 1
        if seen[_norm(name)] > 1:
            name = f"{name} {seen[_norm(name)]}"
        diet = str(r.get("diet") or "").strip().lower()
        diet = "" if diet in ("nan", "none") else diet
        cons = _list(r.get("constraints"))
        if diet in DIETS and diet not in cons:
            cons.insert(0, diet)
        energy = str(r.get("energy") or "medium").strip().lower()
        out.append({
            "name": name,
            "budget": _int(r.get("budget")),
            "start": _time(r.get("start"), "10:00"),
            "end": _time(r.get("end"), "22:00"),
            "constraints": cons,
            "interests": _list(r.get("interests"))[:5],
            "energy": energy if energy in ENERGY else "medium",
        })
    return out


def merge(members: list[dict]) -> dict:
    """-> {"prefs": partial preferences, "notes": [...], "conflict": str | None}"""
    if len(members) < 2:
        return {"prefs": {}, "notes": [], "conflict": "Add at least two people."}
    n = len(members)
    notes: list[str] = []

    low = min(members, key=lambda m: m["budget"])
    budget = low["budget"]
    if any(m["budget"] != budget for m in members):
        notes.append(f"Budget: ₹{budget} each, the lowest ({low['name']}), so ₹{budget * n} for {n} people.")
    else:
        notes.append(f"Budget: ₹{budget} each, ₹{budget * n} for {n} people.")

    starts = [(to_min(m["start"]), m["name"]) for m in members]
    ends = [(to_min(m["end"]) if to_min(m["end"]) > to_min(m["start"]) else to_min(m["end"]) + 1440, m["name"]) for m in members]
    (s, s_who), (e, e_who) = max(starts), min(ends)
    conflict = None
    if e - s < MIN_OVERLAP:
        conflict = (f"There's no hour when everyone is free: {s_who} is free from {fmt(s)} but {e_who} has to leave "
                    f"by {fmt(e % 1440)}. Change someone's times, or plan without them.")
    else:
        why = []
        if any(st != s for st, _ in starts):
            why.append(f"{s_who} is free from {fmt(s)}")
        if any(en != e for en, _ in ends):
            why.append(f"{e_who} leaves at {fmt(e % 1440)}")
        notes.append(f"Time: everyone is free {fmt(s)}–{fmt(e % 1440)}" + (f" ({'; '.join(why)})." if why else "."))

    cons: list[str] = []
    by: dict[str, list[str]] = {}
    for m in members:
        for c in m["constraints"]:
            by.setdefault(c, []).append(m["name"])
            if c not in cons:
                cons.append(c)
    for c in cons:
        if len(by[c]) < n:
            notes.append(f"{c.replace('_', ' ').capitalize()} for everyone, because of {', '.join(by[c])}.")

    count = Counter(i for m in members for i in dict.fromkeys(m["interests"]))
    shared = [i for i, k in count.most_common() if k > 1]
    firsts = [m["interests"][0] for m in members if m["interests"]]
    interests = list(dict.fromkeys(shared + firsts + [i for i, _ in count.most_common()]))[:MAX_INTERESTS]
    for f in firsts:  # never drop someone's favourite to make room
        if f not in interests:
            interests[-1] = f
    if shared:
        notes.append("Shared interests: " + ", ".join(f"{i} ({count[i]} of {n})" for i in shared[:3]) + ".")

    tired = min(members, key=lambda m: ENERGY[m["energy"]])
    energy = tired["energy"]
    if any(m["energy"] != energy for m in members):
        notes.append(f"Pace: set by the lowest energy ({tired['name']}: {energy}).")

    prefs = {
        "budget": f"{budget} each", "budget_basis": "per_person",
        "available_time": f"{fmt(s)}-{fmt(e % 1440)}" if not conflict else None, "start_time": fmt(s) if not conflict else None,
        "mood": {"low": "tired, wants something easy", "medium": "up for a nice outing", "high": "energetic"}[energy],
        "interests": interests, "constraints": cons, "group_size": n, "group_type": "friends",
    }
    return {"prefs": prefs, "notes": notes, "conflict": conflict}


def request_message(members: list[dict], merged: dict, base: dict) -> str:
    """The user message for a group run: merged preferences, who's who, and what the plan must do for them."""
    import json

    prefs = {**base, **{k: v for k, v in merged["prefs"].items() if v is not None}}
    people = [{k: m[k] for k in ("name", "budget", "start", "end", "constraints", "interests", "energy")} for m in members]
    return ("Plan a Saturday for a group of friends. Merged preferences (JSON):\n" + json.dumps(prefs, ensure_ascii=False)
            + "\nThe people (JSON):\n" + json.dumps(people, ensure_ascii=False)
            + "\nHow the preferences were merged: " + " ".join(merged["notes"])
            + "\nFor every item set for_members to the names it is mainly for (use everyone's name for shared stops "
              "like meals). Every person must have at least one stop that matches their own interests, and each "
              "why_it_fits should say who it is for and why.")


FOOD_WORDS = {"food": ["restaurant", "street_food", "cafe"], "coffee": ["cafe"], "cafes": ["cafe"],
              "street food": ["street_food"], "dessert": ["cafe"], "eating out": ["restaurant"]}


def _categories(interest: str) -> set[str]:
    w = interest.strip().lower()
    for k in (w, w.rstrip("s"), w + "s"):
        if k in INTEREST_MAP:
            return set(INTEREST_MAP[k])
        if k in FOOD_WORDS:
            return set(FOOD_WORDS[k])
    return set()


def _matches(item: dict, place: dict | None, interests: list[str]) -> bool:
    text = " ".join(str(item.get(k) or "") for k in ("title", "description", "why_it_fits")).lower()
    cat = (place or {}).get("category")
    for i in interests:
        if i in text or i.rstrip("s") in text or (cat and cat in _categories(i)):
            return True
    return False


def fairness(items: list[dict], members: list[dict], places: dict[str, dict] | None = None) -> tuple[list[str], list[str]]:
    """-> (fails, warnings). Every member needs a stop tagged for them (for_members) that matches one of their
    interests, by place category or by name in the stop's text. "everyone" counts for shared stops like meals."""
    if not members:
        return [], []
    places = places or {}
    names = {_norm(m["name"]): m for m in members}
    theirs: dict[str, list[dict]] = {k: [] for k in names}
    fails, warns = [], []
    for it in items:
        tagged = it.get("for_members") or []
        if isinstance(tagged, str):
            tagged = [tagged]
        for t in tagged:
            k = _norm(t)
            if k in ("everyone", "all", "group", "the group", "all of us"):
                for lst in theirs.values():
                    lst.append(it)
            elif k in names:
                theirs[k].append(it)
            else:
                warns.append(f"'{it.get('title')}' is tagged for '{t}', who isn't in the group.")
    for k, m in names.items():
        likes = ", ".join(m["interests"][:3]) or "anything"
        if not theirs[k]:
            fails.append(f"Nothing in the plan is tagged for {m['name']} (likes {likes}): add their name to "
                         "for_members on a stop that suits them, or add one.")
        elif m["interests"] and not any(_matches(it, places.get(it.get("place_id") or ""), m["interests"]) for it in theirs[k]):
            fails.append(f"None of {m['name']}'s stops matches what they like ({likes}): include a stop for "
                         f"{', '.join(m['interests'][:2])}, tagged with their name.")
    return fails, warns
