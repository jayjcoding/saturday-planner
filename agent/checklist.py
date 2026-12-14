"""'What to carry' checklist derived from the final plan: weather, air quality, stops, transport, group."""
from __future__ import annotations

from .planning import to_min

OUTDOOR = {"park", "nature", "heritage", "market"}
TICKETED = {"theatre", "cinema", "live_music"}
ID_PLACES = {"museum", "heritage", "gallery"}


def packing_list(plan: dict) -> list[dict]:
    items = plan.get("items") or []
    cats = {(i.get("place") or {}).get("category") for i in items if i.get("place")}
    prefs = plan.get("prefs") or {}
    w = plan.get("weather") or {}
    blocks = w.get("blocks") or {}
    rain = max((b.get("rain_pct", 0) for b in blocks.values()), default=0)
    temps = [b.get("temp_c") for b in blocks.values() if b.get("temp_c") is not None]
    hot = max(temps, default=0) >= 30
    evening_temp = (blocks.get("evening") or blocks.get("night") or {}).get("temp_c")
    aq = w.get("air_quality") or {}
    aqi = aq.get("us_aqi_max_daytime", aq.get("us_aqi_now"))
    outdoor_evening = any(
        (i.get("place") or {}).get("category") in {"park", "nature"} and to_min(i["end"]) >= 17 * 60 for i in items if i.get("place")
    )
    span = (plan.get("totals") or {}).get("span_min", 0)

    out: list[dict] = []

    def add(icon: str, what: str, why: str):
        out.append({"icon": icon, "item": what, "why": why})

    if rain >= 40:
        add("☂️", "Umbrella or rain jacket", f"up to {rain}% chance of rain")
    if hot and cats & OUTDOOR:
        add("🧢", "Cap and sunscreen", f"~{max(temps)}°C with time outdoors")
    if cats & OUTDOOR or hot:
        add("💧", "Water bottle", "outdoor time" if cats & OUTDOOR else "warm day")
    if aqi is not None and aqi > 150:
        add("😷", "N95 mask", f"air quality ~{aqi} US AQI")
    if evening_temp is not None and evening_temp <= 20:
        add("🧥", "Light jacket", f"evening ~{evening_temp}°C")
    if outdoor_evening:
        add("🦟", "Mosquito repellent", "green spaces around dusk")
    if prefs.get("transport") in ("auto", None) or "street_food" in cats or "market" in cats:
        add("💵", "UPI + a little cash", "autos, street food and small stalls")
    if cats & ID_PLACES:
        add("🪪", "Photo ID", "museum / heritage tickets")
    if cats & TICKETED:
        add("🎟️", "Book tickets ahead", "shows can sell out on Saturdays")
    if prefs.get("transport") == "walk" or cats & {"park", "nature", "heritage"}:
        add("👟", "Comfortable shoes", "walking between or around stops")
    if span >= 300:
        add("🔋", "Power bank", f"{span // 60}h+ out with maps and payments")
    if prefs.get("group_type") == "family" or "kid_friendly" in (prefs.get("constraints") or []):
        add("🍪", "Snacks and wipes for the kids", "family day")
    if "bookshop" in cats or "market" in cats:
        add("🛍️", "Tote bag", "for books or market finds")
    return out
