"""Rendering of a finished plan.

Plans can come from the model or from a shared link (i.e. anyone), so every value placed into custom HTML is
escaped with `e()` and every URL passes through `safe_url()`.
"""
from __future__ import annotations

from html import escape

import pydeck as pdk
import streamlit as st

from agent.checklist import packing_list

from . import exports, share_link, theme

MODE_ICON = {"walk": "🚶", "auto": "🛺", "cab": "🚕", "metro/bus": "🚇", "drive": "🚗"}
SKY_ICON = {"clear": "☀️", "partly cloudy": "⛅", "fog": "🌫️", "rain": "🌧️", "snow": "❄️", "thunderstorm": "⛈️", "mixed": "🌤️"}
CAT_ICON = {
    "park": "🌳", "nature": "🏞️", "museum": "🏛️", "gallery": "🖼️", "heritage": "🏰", "theatre": "🎭", "live_music": "🎶",
    "pub": "🍺", "bookshop": "📚", "library": "📖", "cinema": "🎬", "games": "🎳", "market": "🛍️", "mall": "🏬",
    "sports": "🧗", "cafe": "☕", "restaurant": "🍽️", "street_food": "🥟", "dessert": "🍦",
}


def e(v) -> str:
    return escape(str(v))


def safe_url(url) -> str | None:
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else None


def chips(items: list[tuple[str, str]]) -> str:
    return '<div class="chips">' + "".join(f'<span class="chip {e(cls)}">{e(text)}</span>' for text, cls in items if text) + "</div>"


def header(plan: dict):
    prefs = plan.get("prefs") or {}
    st.markdown(f"### {e(plan.get('title') or 'Your Saturday')}")
    where = plan.get("city") or ""
    if plan.get("area"):
        where = f"{plan['area']}, {where}"
    c = [
        (f"📍 {where}", ""),
        (f"📅 {plan.get('saturday')}", ""),
        (f"🙂 {prefs.get('mood')}" if prefs.get("mood") else "", ""),
        (f"⚡ {prefs.get('pace')} pace" if prefs.get("pace") else "", ""),
        (f"{MODE_ICON.get({'public': 'metro/bus', 'own': 'drive'}.get(prefs.get('transport'), prefs.get('transport')), '🛺')} {prefs.get('transport')}" if prefs.get("transport") else "", ""),
        (f"👥 {prefs.get('group_size')} · {prefs.get('group_type') or ''}" if (prefs.get("group_size") or 1) != 1 else "", ""),
    ] + [(f"✓ {str(x).replace('_', ' ')}", "good") for x in prefs.get("constraints") or []]
    st.markdown(chips(c), unsafe_allow_html=True)
    if plan.get("summary"):
        st.write(plan["summary"])


def weather_strip(plan: dict):
    w = plan.get("weather")
    if not w:
        return
    cells = []
    for name, b in (w.get("blocks") or {}).items():
        cells.append(f"<div>{SKY_ICON.get(b.get('sky'), '🌤️')} <b>{e(b.get('temp_c'))}°C</b><br>{e(name)} · rain {e(b.get('rain_pct'))}%</div>")
    if w.get("sunset"):
        cells.append(f"<div>🌇 <b>{e(w['sunset'])}</b><br>sunset</div>")
    aq = w.get("air_quality")
    if aq:
        val = aq.get("us_aqi_max_daytime", aq.get("us_aqi_now"))
        cells.append(f"<div>🫁 <b>AQI {e(val)}</b><br>{e(aq.get('label', ''))}{' (now)' if 'us_aqi_now' in aq else ''}</div>")
    st.markdown('<div class="wx">' + "".join(cells) + "</div>", unsafe_allow_html=True)


def metrics(plan: dict):
    t = plan["totals"]
    budget = plan.get("budget_inr")
    m1, m2, m3, m4 = st.columns(4)
    over = budget is not None and t["total_inr"] > budget
    n = (plan.get("prefs") or {}).get("group_size") or 1
    m1.metric("Est. cost" + (f" ({n} people)" if n > 1 else ""), f"₹{t['total_inr']:,}", (f"₹{abs(budget - t['total_inr']):,} {'over' if over else 'left'}") if budget is not None else None,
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
            html.append(f'<div class="leg">{MODE_ICON.get(leg.get("mode"), "➡️")} {e(leg.get("mode"))} · {e(leg.get("km"))} km · ~{e(leg.get("minutes"))} min · ₹{e(leg.get("cost_inr"))}{routed}</div>')
        n += 1 if p else 0
        label = str(n) if p else "•"
        title = e(it.get("title", ""))
        if p:
            url = safe_url(p.get("maps_url"))
            title += f' · <a href="{e(url)}" target="_blank">{e(p.get("name"))}</a>' if url else f" · {e(p.get('name'))}"
        elif safe_url(it.get("link")):
            title += f' · <a href="{e(it["link"])}" target="_blank">event link ↗</a>'
        meta = []
        if p:
            meta.append((f"{CAT_ICON.get(p.get('category'), '📍')} {str(p.get('category', '')).replace('_', ' ')}", ""))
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
        if plan.get("members") and it.get("for_members"):
            who = it["for_members"] if isinstance(it["for_members"], list) else [it["for_members"]]
            meta.append(("👥 for " + ", ".join(str(w) for w in who[:6]), "good"))
        wiki = (p or {}).get("wiki")
        wiki_html = ""
        if wiki:
            img = f'<img src="{e(safe_url(wiki.get("image")))}" alt="">' if safe_url(wiki.get("image")) else ""
            more = f' <a href="{e(safe_url(wiki.get("url")))}" target="_blank">Wikipedia ↗</a>' if safe_url(wiki.get("url")) else ""
            wiki_html = f'<div class="wiki">{img}<div>{e(wiki.get("extract", ""))}{more}</div></div>'
        html.append(
            f'<div class="stop{"" if p else " generic"}" data-n="{label}">'
            f'<div class="time">{e(it.get("start"))} – {e(it.get("end"))}</div>'
            f'<div class="title">{title}</div>'
            f"{chips(meta)}"
            + (f'<div class="desc">{e(it["description"])}</div>' if it.get("description") else "")
            + f'<div class="why">💡 <b>{"Why it fits the group" if plan.get("members") else "Why it fits you"}:</b> {e(it.get("why_it_fits", ""))}</div>'
            f"{wiki_html}</div>"
        )
    html.append("</div>")
    st.markdown("".join(html), unsafe_allow_html=True)


def tradeoffs_and_plan_b(plan: dict):
    c1, c2 = st.columns(2)
    with c1:
        items = "".join(f"<li>{e(x)}</li>" for x in plan.get("tradeoffs") or []) or "<li>None worth flagging.</li>"
        st.markdown(f'<div class="panel"><h4>⚖️ Trade-offs</h4><ul>{items}</ul></div>', unsafe_allow_html=True)
    with c2:
        pb = plan.get("plan_b") or {}
        st.markdown(
            f'<div class="panel"><h4>☔ Plan B</h4><p><b>If</b> {e(pb.get("if", "—"))}</p><p><b>Then</b> {e(pb.get("then", "—"))}</p></div>',
            unsafe_allow_html=True,
        )
    if plan.get("assumptions") or plan.get("warnings"):
        with st.expander(f"🔎 Assumptions & things to check ({len(plan.get('assumptions', [])) + len(plan.get('warnings', []))})"):
            for a in plan.get("assumptions", []):
                st.text(f"🤔 {a}")
            for w in plan.get("warnings", []):
                st.text(f"⚠️ {w}")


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
        pdk.Deck(layers=layers, initial_view_state=pdk.ViewState(latitude=lat, longitude=lon, zoom=zoom), tooltip={"text": "{n}. {name}"}, map_provider="carto", map_style=pdk.map_styles.CARTO_DARK if theme.is_dark() else pdk.map_styles.CARTO_LIGHT),
        height=430,
    )
    st.caption("Route: " + ("real road route (OSRM)" if plan.get("route_geometry") else "straight lines between stops") + " · Map data © OpenStreetMap")
    if safe_url(plan.get("route_url")):
        st.link_button("🧭 Open full route in Google Maps", plan["route_url"])


def cost_breakdown(plan: dict):
    rows = []
    for it in plan["items"]:
        leg = it.get("travel_in")
        if leg and leg.get("cost_inr"):
            rows.append((f"{MODE_ICON.get(leg.get('mode'), '➡️')} to {(it.get('place') or {}).get('name', '')}", leg["cost_inr"], "travel"))
        if it.get("est_cost_inr"):
            rows.append((f"{CAT_ICON.get((it.get('place') or {}).get('category'), '📍')} {it.get('title', '')}", it["est_cost_inr"], "place"))
    st.markdown("##### 💸 Where the money goes")
    if not rows:
        st.caption("Everything in this plan is free. 🎉")
        return
    top = max(v for _, v, _ in rows) or 1
    html = ['<div class="bars">']
    for label, val, kind in rows:
        pct = max(3, round(100 * val / top))
        html.append(f'<div class="bar-row"><div class="bar-label">{e(label)}</div>'
                    f'<div class="bar-track"><div class="bar {e(kind)}" style="width:{pct}%"></div></div><div class="bar-val">₹{e(val)}</div></div>')
    html.append("</div>")
    st.markdown("".join(html), unsafe_allow_html=True)
    budget = plan.get("budget_inr")
    if budget:
        pct = round(100 * plan["totals"]["total_inr"] / budget)
        st.progress(min(pct, 100) / 100, text=f"{pct}% of your ₹{budget:,} budget" + (" ⚠️ over budget" if pct > 100 else ""))


def checklist(plan: dict):
    items = packing_list(plan)
    if not items:
        return
    st.markdown("##### 🎒 What to carry")
    cols = st.columns(2)
    for k, x in enumerate(items):
        cols[k % 2].markdown(f"{x['icon']} **{e(x['item'])}** · <span style='opacity:.7'>{e(x['why'])}</span>", unsafe_allow_html=True)


def share(plan: dict, key: str = "share"):
    c1, c2, c3 = st.columns(3)
    safe = "".join(ch if ch.isalnum() else "-" for ch in (plan.get("title") or "saturday").lower()).strip("-")[:40] or "saturday"
    c1.download_button("📅 Add to calendar (.ics)", exports.to_ics(plan), file_name=f"{safe}.ics", mime="text/calendar", width="stretch", key=f"{key}-ics")
    c2.download_button("📝 Download as Markdown", exports.to_markdown(plan), file_name=f"{safe}.md", mime="text/markdown", width="stretch", key=f"{key}-md")
    c3.link_button("💬 Share on WhatsApp", exports.whatsapp_url(plan), width="stretch")
    token = share_link.encode(plan)
    if token:
        base = (getattr(st.context, "url", None) or "").split("?")[0]
        st.caption("🔗 Shareable link (opens this exact plan, no login needed):")
        st.code(f"{base}?plan={token}" if base else f"?plan={token}", language=None, wrap_lines=True)
    st.caption("Copy & paste:")
    st.code(exports.to_share_text(plan), language=None)


def group_panel(plan: dict):
    members = plan.get("members") or []
    if not members:
        return
    counts = {m["name"]: 0 for m in members}
    for it in plan["items"]:
        who = it.get("for_members") or []
        tags = {str(w).casefold() for w in (who if isinstance(who, list) else [who])}
        everyone = bool(tags & {"everyone", "all", "group", "the group", "all of us"})
        for k in counts:  # once per stop, even if tagged by name and as "everyone"
            if everyone or k.casefold() in tags:
                counts[k] += 1
    with st.expander(f"👥 The group ({len(members)}): how everyone's preferences were combined"):
        rows = "".join(
            f"<tr><td><b>{e(m['name'])}</b></td><td>₹{e(m['budget'])}</td><td>{e(m['start'])}–{e(m['end'])}</td>"
            f"<td>{e(', '.join(m['interests']) or '—')}</td><td>{e(', '.join(m['constraints']) or '—')}</td>"
            f"<td>{e(m['energy'])}</td><td>{counts.get(m['name'], 0)}</td></tr>" for m in members)
        st.markdown('<table class="grp"><tr><th>Who</th><th>Budget</th><th>Free</th><th>Likes</th><th>Needs</th>'
                    f'<th>Energy</th><th>Stops for them</th></tr>{rows}</table>', unsafe_allow_html=True)
        for n in plan.get("group_notes") or []:
            st.text(f"• {n}")


def render(plan: dict, key: str = "plan"):
    header(plan)
    weather_strip(plan)
    metrics(plan)
    group_panel(plan)
    tab_it, tab_map, tab_share = st.tabs(["🗓️ Itinerary", "🗺️ Map", "📤 Share & export"])
    with tab_it:
        timeline(plan)
        tradeoffs_and_plan_b(plan)
        c1, c2 = st.columns([3, 2])
        with c1:
            cost_breakdown(plan)
        with c2:
            checklist(plan)
    with tab_map:
        route_map(plan)
    with tab_share:
        share(plan, key)
    st.caption("Places © OpenStreetMap contributors (ODbL) · Weather & air quality: Open-Meteo / MET Norway · Routes: OSRM · Blurbs: Wikipedia. Costs and crowd levels are estimates.")
