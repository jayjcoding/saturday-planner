"""Place discovery: OSM Overpass (live) with a curated fallback dataset.

OSM has no prices or crowd data, so we attach transparent heuristics:
`est_cost_inr` (per person) and `crowd` (low / medium / high), both labelled as estimates.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from . import geo

# category -> OSM filters, typical per-person cost (INR), crowd level, outdoor?
CATEGORIES: dict[str, dict] = {
    "park": {"osm": ['["leisure"="park"]', '["leisure"="garden"]'], "cost": 0, "crowd": "medium", "outdoor": True},
    "nature": {"osm": ['["leisure"="nature_reserve"]', '["natural"="water"]["water"="lake"]'], "cost": 0, "crowd": "low", "outdoor": True},
    "museum": {"osm": ['["tourism"="museum"]'], "cost": 100, "crowd": "low", "outdoor": False},
    "gallery": {"osm": ['["tourism"="gallery"]', '["amenity"="arts_centre"]'], "cost": 50, "crowd": "low", "outdoor": False},
    "heritage": {"osm": ['["historic"~"monument|fort|palace|castle"]["tourism"="attraction"]'], "cost": 50, "crowd": "medium", "outdoor": True},
    "theatre": {"osm": ['["amenity"="theatre"]'], "cost": 400, "crowd": "medium", "outdoor": False},
    "live_music": {"osm": ['["amenity"="music_venue"]', '["live_music"="yes"]'], "cost": 600, "crowd": "high", "outdoor": False},
    "pub": {"osm": ['["amenity"~"^(pub|bar)$"]'], "cost": 900, "crowd": "high", "outdoor": False, "alcohol": True},
    "bookshop": {"osm": ['["shop"="books"]'], "cost": 0, "crowd": "low", "outdoor": False},
    "library": {"osm": ['["amenity"="library"]'], "cost": 0, "crowd": "low", "outdoor": False},
    "cinema": {"osm": ['["amenity"="cinema"]'], "cost": 300, "crowd": "high", "outdoor": False},
    "games": {"osm": ['["leisure"~"bowling_alley|amusement_arcade|escape_game"]'], "cost": 600, "crowd": "medium", "outdoor": False},
    "market": {"osm": ['["amenity"="marketplace"]'], "cost": 200, "crowd": "high", "outdoor": True},
    "mall": {"osm": ['["shop"="mall"]'], "cost": 0, "crowd": "high", "outdoor": False},
    "sports": {"osm": ['["leisure"="sports_centre"]["name"~"climb|boulder|skate|swim",i]'], "cost": 500, "crowd": "medium", "outdoor": False},
    # food
    "cafe": {"osm": ['["amenity"="cafe"]'], "cost": 350, "crowd": "medium", "outdoor": False, "food": True},
    "restaurant": {"osm": ['["amenity"="restaurant"]'], "cost": 550, "crowd": "medium", "outdoor": False, "food": True},
    "street_food": {"osm": ['["amenity"="fast_food"]'], "cost": 200, "crowd": "medium", "outdoor": False, "food": True},
    "dessert": {"osm": ['["amenity"="ice_cream"]', '["shop"~"bakery|confectionery"]'], "cost": 150, "crowd": "low", "outdoor": False, "food": True},
}

INTEREST_MAP: dict[str, list[str]] = {
    "walks": ["park", "nature"], "nature": ["nature", "park"], "outdoors": ["park", "nature"],
    "parks": ["park"], "music": ["live_music", "theatre", "pub"], "art": ["gallery", "museum"],
    "culture": ["museum", "heritage", "gallery"], "history": ["heritage", "museum"],
    "museums": ["museum"], "books": ["bookshop", "library"], "reading": ["library", "bookshop"],
    "movies": ["cinema"], "games": ["games"], "shopping": ["market", "mall"],
    "theatre": ["theatre"], "nightlife": ["pub", "live_music"], "sports": ["sports"],
    "relax": ["park", "gallery"], "photography": ["heritage", "park"],
}
DEFAULT_ACTIVITY_CATS = ["park", "museum", "gallery"]
FOOD_CATS = ["cafe", "restaurant", "street_food"]
MAX_ACTIVITY_CATS = 4  # each category is ~1 Nominatim request (1 req/s) when Overpass is down

MEAT_CUISINES = {"steak_house", "barbecue", "bbq", "seafood", "chicken", "kebab", "fish", "burger", "wings", "mughlai", "biryani"}
VEG_FRIENDLY_CUISINES = {"vegetarian", "vegan", "south_indian", "indian", "udupi", "gujarati", "rajasthani", "jain", "cafe", "coffee_shop", "dessert", "ice_cream", "pizza", "italian", "bakery"}

FALLBACK_DIR = Path(__file__).resolve().parent.parent / "data" / "fallback"


def interests_to_categories(interests: list[str]) -> list[str]:
    """Round-robin across interests so each one gets its best category before any gets a second."""
    per_interest: list[list[str]] = []
    for i in interests:
        word = i.strip().lower()
        for k in (word, word.rstrip("s"), word + "s"):
            if k in INTEREST_MAP:
                per_interest.append(INTEREST_MAP[k])
                break
    out: list[str] = []
    for rank in range(max((len(x) for x in per_interest), default=0)):
        for cats in per_interest:
            if rank < len(cats) and cats[rank] not in out:
                out.append(cats[rank])
    return out[:MAX_ACTIVITY_CATS] or DEFAULT_ACTIVITY_CATS


def _veg_status(tags: dict) -> str:
    diet = tags.get("diet:vegetarian", "")
    if diet == "only" or tags.get("diet:vegan") == "only":
        return "veg_only"
    if diet == "yes":
        return "veg_options"
    cuisines = set(tags.get("cuisine", "").lower().replace(" ", "").split(";")) - {""}
    if cuisines & {"vegetarian", "vegan", "jain", "udupi"}:
        return "veg_only"
    if cuisines and cuisines <= MEAT_CUISINES:
        return "meat_focused"
    if cuisines & VEG_FRIENDLY_CUISINES:
        return "likely_veg_options"
    return "unknown"


def _score(tags: dict) -> float:
    s = 0.0
    s += 2 if ("wikidata" in tags or "wikipedia" in tags) else 0
    s += 1 if "opening_hours" in tags else 0
    s += 1 if ("website" in tags or "contact:website" in tags) else 0
    s += 1 if tags.get("tourism") == "attraction" else 0
    s += 0.5 if "cuisine" in tags else 0
    return s


def _area(tags: dict) -> str:
    for k in ("addr:suburb", "addr:neighbourhood", "addr:district", "addr:street", "addr:city"):
        if tags.get(k):
            return tags[k]
    return ""


def _make_place(pid: str, name: str, cat: str, lat: float, lon: float, tags: dict, center, source: str) -> dict:
    spec = CATEGORIES[cat]
    cost = spec["cost"]
    if tags.get("fee") == "no":
        cost = 0
    p = {
        "id": pid,
        "name": name,
        "category": cat,
        "area": _area(tags),
        "lat": round(lat, 5),
        "lon": round(lon, 5),
        "dist_km": round(geo.haversine_km(center[0], center[1], lat, lon), 1),
        "opening_hours": tags.get("opening_hours"),
        "est_cost_inr": int(tags.get("est_cost_inr", cost)),
        "crowd": tags.get("crowd", spec["crowd"]),
        "outdoor": spec["outdoor"],
        "source": source,
    }
    if spec.get("food"):
        p["cuisine"] = tags.get("cuisine")
        p["veg"] = tags.get("veg") or _veg_status(tags)
    if spec.get("alcohol"):
        p["serves_alcohol"] = True
    if tags.get("wikipedia"):
        p["wikipedia"] = tags["wikipedia"]
    if tags.get("wikidata"):
        p["wikidata"] = tags["wikidata"]
    if tags.get("website") or tags.get("contact:website"):
        p["website"] = tags.get("website") or tags.get("contact:website")
    return p


NOMINATIM_PHRASES: dict[str, list[str]] = {
    "park": ["park", "garden"], "nature": ["lake"], "museum": ["museum"],
    "gallery": ["art gallery"], "heritage": ["monument"], "theatre": ["theatre"],
    "live_music": ["music venue"], "pub": ["pub"], "bookshop": ["book shop"], "library": ["library"],
    "cinema": ["cinema"], "games": ["bowling alley"], "market": ["marketplace"], "mall": ["mall"],
    "sports": ["sports centre"], "cafe": ["cafe"], "restaurant": ["restaurant"],
    "street_food": ["fast food"], "dessert": ["ice cream"],
}


def _rank(cands: list[tuple[dict, dict]], cats: list[str], center, per_cat: int, source: str) -> list[dict]:
    """cands: (tags, {id, name, lat, lon}) -> top places per requested category."""
    by_cat: dict[str, list[tuple[float, dict]]] = {c: [] for c in cats}
    seen: set[str] = set()
    for tags, el in cands:
        name = el["name"]
        if not name or name.lower() in seen:
            continue
        cat = _match_category(tags, cats)
        if not cat:
            continue
        seen.add(name.lower())
        place = _make_place(el["id"], name, cat, el["lat"], el["lon"], tags, center, source)
        by_cat[cat].append((_score(tags) - place["dist_km"] / 3, place))
    out: list[dict] = []
    for c in cats:
        out += [p for _, p in sorted(by_cat[c], key=lambda x: -x[0])[:per_cat]]
    return out


def search_overpass(lat: float, lon: float, cats: list[str], radius_m: int, per_cat: int) -> list[dict]:
    parts = [f'nwr{f}["name"](around:{radius_m},{lat},{lon});' for c in cats for f in CATEGORIES[c]["osm"]]
    q = f"[out:json][timeout:20];({''.join(parts)});out center tags 400;"
    cands = []
    for el in geo.overpass(q):
        tags = el.get("tags", {})
        plat = el.get("lat") or (el.get("center") or {}).get("lat")
        plon = el.get("lon") or (el.get("center") or {}).get("lon")
        if plat is None or plon is None:
            continue
        name = tags.get("name:en") or tags.get("name")
        cands.append((tags, {"id": f"osm-{el['type'][0]}{el['id']}", "name": name, "lat": plat, "lon": plon}))
    return _rank(cands, cats, (lat, lon), per_cat, "osm")


def search_nominatim(lat: float, lon: float, cats: list[str], radius_m: int, per_cat: int, veg: bool = False) -> list[dict]:
    dlat = radius_m / 111_000
    dlon = radius_m / (111_000 * max(0.2, math.cos(math.radians(lat))))
    viewbox = f"{lon - dlon},{lat + dlat},{lon + dlon},{lat - dlat}"
    cands = []
    errors = 0
    for c in cats:
        phrases = list(NOMINATIM_PHRASES.get(c, []))
        if veg and c == "restaurant":
            phrases.insert(0, "vegetarian restaurant")
        for ph in phrases:
            try:
                rows = geo.nominatim({"q": ph, "viewbox": viewbox, "bounded": 1, "limit": 15, "extratags": 1, "addressdetails": 1})
            except Exception:
                errors += 1
                continue
            for r in rows:
                tags = dict(r.get("extratags") or {})
                tags[r.get("category", "")] = r.get("type", "")
                addr = r.get("address") or {}
                for k in ("suburb", "neighbourhood", "city_district", "road"):
                    if addr.get(k):
                        tags.setdefault(f"addr:{k}", addr[k])
                tags["addr:district"] = tags.pop("addr:city_district", None) or tags.get("addr:district")
                tags["addr:street"] = tags.pop("addr:road", None) or tags.get("addr:street")
                tags = {k: v for k, v in tags.items() if v}
                cands.append((tags, {"id": f"osm-{r.get('osm_type', 'x')[0]}{r.get('osm_id')}", "name": r.get("name"), "lat": float(r["lat"]), "lon": float(r["lon"])}))
    if errors and not cands:
        raise RuntimeError("Nominatim unavailable")
    return _rank(cands, cats, (lat, lon), per_cat, "osm")


def search_live(lat: float, lon: float, cats: list[str], radius_m: int = 7000, per_cat: int = 4, veg: bool = False) -> tuple[list[dict], str]:
    """Live OSM data: Overpass first, Nominatim if Overpass is down. -> (places, provider)."""
    try:
        found = search_overpass(lat, lon, cats, radius_m, per_cat)
        if found:
            return found, "Overpass"
    except Exception:
        pass
    return search_nominatim(lat, lon, cats, radius_m, per_cat, veg), "Nominatim"


def _match_category(tags: dict, cats: list[str]) -> str | None:
    """Map an OSM element back to the first requested category whose filter it satisfies."""
    import re

    for c in cats:
        for f in CATEGORIES[c]["osm"]:
            ok = True
            for k, op, v in re.findall(r'\["([^"]+)"(=|~)"([^"]+)"(?:,i)?\]', f):
                val = tags.get(k)
                if val is None:
                    ok = False
                elif op == "=" and val != v:
                    ok = False
                elif op == "~" and not re.search(v, val, re.I):
                    ok = False
            if ok:
                return c
    return None


CITY_ALIASES = {"bengaluru": "bangalore", "bombay": "mumbai", "new delhi": "delhi"}


def fallback_places(city: str, cats: list[str], center: tuple[float, float] | None) -> list[dict]:
    key = city.strip().lower()
    path = FALLBACK_DIR / f"{CITY_ALIASES.get(key, key)}.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    center = center or (data["center"]["lat"], data["center"]["lon"])
    out = []
    for i, p in enumerate(data["places"]):
        if p["category"] not in cats:
            continue
        tags = {k: v for k, v in p.items() if k in ("opening_hours", "cuisine", "est_cost_inr", "crowd", "veg", "wikipedia")}
        tags["addr:suburb"] = p.get("area", "")
        out.append(_make_place(f"fb-{path.stem[:3]}{i}", p["name"], p["category"], p["lat"], p["lon"], tags, center, "fallback"))
    return out


def fallback_cities() -> list[str]:
    return sorted(p.stem.title() for p in FALLBACK_DIR.glob("*.json"))
