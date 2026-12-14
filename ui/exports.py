"""Plan exports: iCalendar (.ics), Markdown, WhatsApp share text."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote


def _ics_escape(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def to_ics(plan: dict) -> str:
    day = plan["date"].replace("-", "")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Saturday Planner//EN", "CALSCALE:GREGORIAN"]
    for n, it in enumerate(plan["items"]):
        p = it.get("place") or {}
        desc = " ".join(x for x in [it.get("description") or "", f"Why: {it.get('why_it_fits') or ''}", p.get("maps_url") or it.get("link") or ""] if x)
        lines += [
            "BEGIN:VEVENT",
            f"UID:{day}-{n}-{abs(hash(it.get('title')))}@saturday-planner",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{day}T{it['start'].replace(':', '')}00",
            f"DTEND:{day}T{it['end'].replace(':', '')}00",
            f"SUMMARY:{_ics_escape(it['title'] + (' · ' + p['name'] if p.get('name') else ''))}",
            f"LOCATION:{_ics_escape(', '.join(x for x in [p.get('name'), p.get('area')] if x))}",
            f"DESCRIPTION:{_ics_escape(desc)}",
        ]
        if p.get("maps_url") or it.get("link"):
            lines.append(f"URL:{p.get('maps_url') or it.get('link')}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def to_markdown(plan: dict) -> str:
    t = plan["totals"]
    out = [f"# {plan.get('title') or 'My Saturday'}", f"_{plan.get('saturday')} · {plan.get('city')}_", "", plan.get("summary") or "", ""]
    for it in plan["items"]:
        p = it.get("place")
        leg = it.get("travel_in")
        if leg:
            out.append(f"   ↓ {leg['mode']} · {leg['km']} km · ~{leg['minutes']} min · ₹{leg['cost_inr']}")
        where = f" — [{p['name']}]({p['maps_url']})" if p else (f" — [link]({it['link']})" if it.get("link") else "")
        out.append(f"**{it['start']}–{it['end']} · {it['title']}**{where}  ~₹{it.get('est_cost_inr', 0)}")
        if it.get("description"):
            out.append(f"   {it['description']}")
        out.append(f"   _Why it fits:_ {it['why_it_fits']}")
        out.append("")
    out.append(f"**Total:** ~₹{t['total_inr']} (budget ₹{plan.get('budget_inr')}) · {t['travel_min']} min travel")
    if plan.get("tradeoffs"):
        out += ["", "## Trade-offs"] + [f"- {x}" for x in plan["tradeoffs"]]
    if plan.get("plan_b"):
        out += ["", "## Plan B", f"If {plan['plan_b'].get('if')} → {plan['plan_b'].get('then')}"]
    if plan.get("route_url"):
        out += ["", f"[Open the route in Google Maps]({plan['route_url']})"]
    return "\n".join(out) + "\n"


def to_share_text(plan: dict) -> str:
    lines = [f"🌤️ {plan.get('title')} ({plan.get('saturday')})"]
    for it in plan["items"]:
        p = it.get("place")
        lines.append(f"{it['start']} {it['title']}" + (f" @ {p['name']}" if p else ""))
    lines.append(f"~₹{plan['totals']['total_inr']} total")
    if plan.get("route_url"):
        lines.append(f"Route: {plan['route_url']}")
    return "\n".join(lines)


def whatsapp_url(plan: dict) -> str:
    return "https://wa.me/?text=" + quote(to_share_text(plan))
