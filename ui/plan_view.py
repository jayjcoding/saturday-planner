"""Rendering of a finished plan. All model-written text is HTML-escaped before it goes into custom HTML."""
from __future__ import annotations

from html import escape

import pydeck as pdk
import streamlit as st

from . import exports

MODE_ICON = {"walk": "🚶", "auto": "🛺", "cab": "🚕", "metro/bus": "🚇", "drive": "🚗"}
SKY_ICON = {"clear": "☀️", "partly cloudy": "⛅", "fog": "🌫️", "rain": "🌧️", "snow": "❄️", "thunderstorm": "⛈️", "mixed": "🌤️"}
CAT_ICON = {
    "park": "🌳", "nature": "🏞️", "museum": "🏛️", "gallery": "🖼️", "heritage": "🏰", "theatre": "🎭", "live_music": "🎶",
    "pub": "🍺", "bookshop": "📚", "library": "📖", "cinema": "🎬", "games": "🎳", "market": "🛍️", "mall": "🏬",
    "sports": "🧗", "cafe": "☕", "restaurant": "🍽️", "street_food": "🥟", "dessert": "🍦",
}


def chips(items: list[tuple[str, str]]) -> str:
    return '<div class="chips">' + "".join(f'<span class="chip {cls}">{escape(text)}</span>' for text, cls in items if text) + "</div>"


def header(plan: dict):
    prefs = plan.get("prefs") or {}
    st.markdown(f"### {escape(plan.get('title') or 'Your Saturday')}")
    where = plan.get("city") or ""
    if plan.get("area"):
        where = f"{plan['area']}, {where}"
    c = [
        (f"📍 {where}", ""),
        (f"📅 {plan.get('saturday')}", ""),
        (f"🙂 {prefs.get('mood')}" if prefs.get("mood") else "", ""),
        (f"⚡ {prefs.get('pace')} pace" if prefs.get("pace") else "", ""),
        (f"{MODE_ICON.get({'public': 'metro/bus', 'own': 'drive'}.get(prefs.get('transport'), prefs.get('transport')), '🛺')} {prefs.get('transport')}" if prefs.get("transport") else "", ""),
        (f"👥 {prefs.get('group_size')} · {prefs.get('group_type') or ''}" if prefs.get("group_size", 1) > 1 else "", ""),
    ] + [(f"✓ {x.replace('_', ' ')}", "good") for x in prefs.get("constraints") or []]
    st.markdown(chips(c), unsafe_allow_html=True)
    if plan.get("summary"):
        st.write(plan["summary"])


def weather_strip(plan: dict):
    w = plan.get("weather")
    if not w:
        return
    cells = []
    for name, b in (w.get("blocks") or {}).items():
        cells.append(f"<div>{SKY_ICON.get(b['sky'], '🌤️')} <b>{b['temp_c']}°C</b><br>{name} · rain {b['rain_pct']}%</div>")
    if w.get("sunset"):
        cells.append(f"<div>🌇 <b>{w['sunset']}</b><br>sunset</div>")
    aq = w.get("air_quality")
    if aq:
        val = aq.get("us_aqi_max_daytime", aq.get("us_aqi_now"))
        cells.append(f"<div>🫁 <b>AQI {val}</b><br>{escape(aq.get('label', ''))}{' (now)' if 'us_aqi_now' in aq else ''}</div>")
    st.markdown('<div class="wx">' + "".join(cells) + "</div>", unsafe_allow_html=True)


def metrics(plan: dict):
    t = plan["totals"]
    budget = plan.get("budget_inr")
    m1, m2, m3, m4 = st.columns(4)
    over = budget is not None and t["total_inr"] > budget
    m1.metric("Est. cost", f"₹{t['total_inr']:,}", (f"₹{abs(budget - t['total_inr']):,} {'over' if over else 'left'}") if budget is not None else None,
              delta_color="inverse" if over else "normal")
    m2.metric("Duration", f"{t['span_min'] // 60}h {t['span_min'] % 60:02d}m", f"of {plan['available_minutes'] // 60}h {plan['available_minutes'] % 60:02d}m free", delta_color="off", delta_arrow="off")
    m3.metric("Travel", f"{t['travel_min']} min", f"₹{t['travel_inr']} fares", delta_color="off", delta_arrow="off")
    m4.metric("Stops", sum(1 for i in plan["items"] if i.get("place")))


def timeline(plan: dict):
    html = ['<div class="tl">']
    n = 0
    for it in plan["items"]:
        p = it.get("place")
        leg = it.get("travel_in")
        if leg:
            routed = " · road route" if leg.get("routed") else ""
            html.append(f'<div class="leg">{MODE_ICON.get(leg["mode"], "➡️")} {escape(leg["mode"])} · {leg["km"]} km · ~{leg["minutes"]} min · ₹{leg["cost_inr"]}{routed}</div>')
        n += 1 if p else 0
        label = str(n) if p else "•"
        title = escape(it["title"])
        if p:
            title += f' · <a href="{escape(p["maps_url"])}" target="_blank">{escape(p["name"])}</a>'
        elif it.get("link"):
            title += f' · <a href="{escape(it["link"])}" target="_blank">event link ↗</a>'
        meta = []
        if p:
            meta.append((f"{CAT_ICON.get(p['category'], '📍')} {p['category'].replace('_', ' ')}", ""))
            if p.get("area"):
                meta.append((p["area"], ""))
            if p.get("veg") in ("veg_only", "veg_options"):
                meta.append(("🥦 veg (OSM)", "good"))
            if p.get("crowd"):
                meta.append((f"👥 {p['crowd']} crowd", "warn" if p["crowd"] == "high" else ""))
            if p.get("opening_hours"):
                meta.append((f"🕒 {p['opening_hours']}", ""))
            if p.get("source") == "fallback":
                meta.append(("📚 curated", ""))
        meta.append((f"~₹{it.get('est_cost_inr', 0)}", ""))
        wiki = (p or {}).get("wiki")
        wiki_html = ""
        if wiki:
            img = f'<img src="{escape(wiki["image"])}" alt="">' if wiki.get("image") else ""
            more = f' <a href="{escape(wiki["url"])}" target="_blank">Wikipedia ↗</a>' if wiki.get("url") else ""
            wiki_html = f'<div class="wiki">{img}<div>{escape(wiki["extract"])}{more}</div></div>'
        html.append(
            f'<div class="stop{"" if p else " generic"}" data-n="{label}">'
            f'<div class="time">{escape(it["start"])} – {escape(it["end"])}</div>'
            f'<div class="title">{title}</div>'
            f"{chips(meta)}"
            + (f'<div class="desc">{escape(it["description"])}</div>' if it.get("description") else "")
            + f'<div class="why">💡 <b>Why it fits you:</b> {escape(it["why_it_fits"])}</div>'
            f"{wiki_html}</div>"
        )
    html.append("</div>")
    st.markdown("".join(html), unsafe_allow_html=True)


def tradeoffs_and_plan_b(plan: dict):
    c1, c2 = st.columns(2)
    with c1:
        items = "".join(f"<li>{escape(x)}</li>" for x in plan.get("tradeoffs") or []) or "<li>None worth flagging.</li>"
        st.markdown(f'<div class="panel"><h4>⚖️ Trade-offs</h4><ul>{items}</ul></div>', unsafe_allow_html=True)
    with c2:
        pb = plan.get("plan_b") or {}
        st.markdown(
            f'<div class="panel"><h4>☔ Plan B</h4><p><b>If</b> {escape(pb.get("if", "—"))}</p><p><b>Then</b> {escape(pb.get("then", "—"))}</p></div>',
            unsafe_allow_html=True,
        )
    if plan.get("assumptions") or plan.get("warnings"):
        with st.expander(f"🔎 Assumptions & things to check ({len(plan.get('assumptions', [])) + len(plan.get('warnings', []))})"):
            for a in plan.get("assumptions", []):
                st.markdown(f"- 🤔 {a}")
            for w in plan.get("warnings", []):
                st.markdown(f"- ⚠️ {w}")


def route_map(plan: dict):
    stops = [i["place"] for i in plan["items"] if i.get("place")]
    if not stops:
        st.info("No mapped stops in this plan.")
        return
    pts = [{"lon": p["lon"], "lat": p["lat"], "name": p["name"], "n": str(k + 1)} for k, p in enumerate(stops)]
    path = plan.get("route_geometry") or [[p["lon"], p["lat"]] for p in stops]
    layers = [
        pdk.Layer("PathLayer", data=[{"path": path}], get_path="path", get_width=6, width_min_pixels=4, get_color=[235, 87, 87, 200]),
        pdk.Layer("ScatterplotLayer", data=pts, get_position="[lon, lat]", get_radius=60, radius_min_pixels=11, get_fill_color=[242, 153, 74, 255],
                  stroked=True, get_line_color=[255, 255, 255], line_width_min_pixels=2, pickable=True),
        pdk.Layer("TextLayer", data=pts, get_position="[lon, lat]", get_text="n", get_size=14, get_color=[255, 255, 255], get_text_anchor="'middle'",
                  get_alignment_baseline="'center'", font_weight=700),
    ]
    lat = sum(p["lat"] for p in pts) / len(pts)
    lon = sum(p["lon"] for p in pts) / len(pts)
    span = max(max(p["lat"] for p in pts) - min(p["lat"] for p in pts), max(p["lon"] for p in pts) - min(p["lon"] for p in pts))
    zoom = 14 if span < 0.01 else 13 if span < 0.03 else 12 if span < 0.07 else 11
    st.pydeck_chart(
        pdk.Deck(layers=layers, initial_view_state=pdk.ViewState(latitude=lat, longitude=lon, zoom=zoom), tooltip={"text": "{n}. {name}"}, map_provider="carto", map_style=pdk.map_styles.CARTO_LIGHT),
        height=430,
    )
    st.caption("Route: " + ("real road route (OSRM)" if plan.get("route_geometry") else "straight lines between stops") + " · Map data © OpenStreetMap")
    if plan.get("route_url"):
        st.link_button("🧭 Open full route in Google Maps", plan["route_url"])


def share(plan: dict, key: str = "share"):
    c1, c2, c3 = st.columns(3)
    safe = "".join(ch if ch.isalnum() else "-" for ch in (plan.get("title") or "saturday").lower()).strip("-")[:40] or "saturday"
    c1.download_button("📅 Add to calendar (.ics)", exports.to_ics(plan), file_name=f"{safe}.ics", mime="text/calendar", width="stretch", key=f"{key}-ics")
    c2.download_button("📝 Download as Markdown", exports.to_markdown(plan), file_name=f"{safe}.md", mime="text/markdown", width="stretch", key=f"{key}-md")
    c3.link_button("💬 Share on WhatsApp", exports.whatsapp_url(plan), width="stretch")
    st.caption("Copy & paste:")
    st.code(exports.to_share_text(plan), language=None)


def render(plan: dict, key: str = "plan"):
    header(plan)
    weather_strip(plan)
    metrics(plan)
    tab_it, tab_map, tab_share = st.tabs(["🗓️ Itinerary", "🗺️ Map", "📤 Share & export"])
    with tab_it:
        timeline(plan)
        tradeoffs_and_plan_b(plan)
    with tab_map:
        route_map(plan)
    with tab_share:
        share(plan, key)
    st.caption("Places © OpenStreetMap contributors (ODbL) · Weather & air quality: Open-Meteo · Routes: OSRM · Blurbs: Wikipedia. Costs and crowd levels are estimates.")
