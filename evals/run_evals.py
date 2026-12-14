"""Agent evals: run scenarios against the real LLM and check properties of the result.

    python -m evals.run_evals                 # all scenarios, model from secrets/env
    python -m evals.run_evals --only brief    # one scenario
    python -m evals.run_evals --model qwen/qwen3.8-27b --repeat 3

Writes evals/results.md. Needs LLM_API_KEY (env or .streamlit/secrets.toml). Uses live data APIs.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import planning  # noqa: E402
from agent.config import load_settings  # noqa: E402
from agent.geo import next_saturday  # noqa: E402
from agent.loop import new_conversation, run_agent  # noqa: E402
from agent.tools import ToolContext  # noqa: E402

Check = tuple[str, Callable[[dict, ToolContext], bool]]


# ----------------------------- reusable checks -----------------------------

def is_plan(out, ctx):
    return out["type"] == "plan"


def is_clarify(out, ctx):
    return out["type"] == "clarify"


def places_are_real(out, ctx):
    """Every stop must be a place a search tool returned (no hallucinated venues)."""
    return all((i["place"] is None) or (i["place"]["id"] in ctx.places) for i in out["plan"]["items"])


def why_for_every_item(out, ctx):
    return all(len((i.get("why_it_fits") or "").strip()) > 15 for i in out["plan"]["items"])


def within_window(out, ctx):
    items = out["plan"]["items"]
    start = planning.to_min(ctx.prefs["start_time"])
    end = start + ctx.prefs["available_minutes"]
    return planning.to_min(items[0]["start"]) >= start - 15 and planning.to_min(items[-1]["end"]) <= end + 15


def within_budget(slack: float = 1.1):
    def check(out, ctx):
        return out["plan"]["totals"]["total_inr"] <= ctx.prefs["budget_inr"] * slack
    check.__name__ = f"within_budget_x{slack}"
    return check


def has_tradeoffs_and_plan_b(out, ctx):
    p = out["plan"]
    return bool(p.get("tradeoffs")) and bool((p.get("plan_b") or {}).get("then"))


def no_meat_focused(out, ctx):
    return all((i["place"] or {}).get("veg") != "meat_focused" for i in out["plan"]["items"])


def no_high_crowd(out, ctx):
    return all((i["place"] or {}).get("crowd") != "high" for i in out["plan"]["items"])


def no_bars(out, ctx):
    return all((i["place"] or {}).get("category") != "pub" for i in out["plan"]["items"])


def min_stops(n):
    def check(out, ctx):
        return sum(1 for i in out["plan"]["items"] if i["place"]) >= n
    check.__name__ = f"at_least_{n}_stops"
    return check


def max_stops(n):
    def check(out, ctx):
        return sum(1 for i in out["plan"]["items"] if i["place"]) <= n
    check.__name__ = f"at_most_{n}_stops"
    return check


def prefs_field(field, expected):
    def check(out, ctx):
        return ctx.prefs.get(field) == expected
    check.__name__ = f"parsed_{field}={expected}"
    return check


def asks_with_options(out, ctx):
    return out["type"] == "clarify" and 2 <= len(out.get("options") or []) <= 4


PLAN_BASICS = [is_plan, places_are_real, why_for_every_item, within_window, has_tradeoffs_and_plan_b]

SCENARIOS = {
    "brief": {
        "input": 'Plan my Saturday. My preferences (JSON):\n{"city": "Bangalore", "budget": 2000, "available_time": "4 hours", '
                 '"mood": "tired but wants to do something fun", "interests": ["food", "music", "walks"], '
                 '"constraints": ["vegetarian", "avoid crowded places"]}',
        "checks": PLAN_BASICS + [within_budget(1.1), no_meat_focused, no_high_crowd, max_stops(4), prefs_field("energy", "low")],
    },
    "vague": {"input": "plan something fun for my saturday", "checks": [is_clarify, asks_with_options]},
    "unknown_city": {"input": "Saturday in Zorblaxia, ₹1500, 3 hours, walks", "checks": [is_clarify, asks_with_options]},
    "tiny_budget": {
        "input": "I'm in Mumbai with only ₹150 for 5 hours this afternoon. I love the sea and art. Vegetarian.",
        "checks": PLAN_BASICS + [within_budget(1.35), no_meat_focused, prefs_field("budget_inr", 150)],
    },
    "family_metro": {
        "input": "Delhi, family of 4 with two kids, ₹1000 per person, 10am to 4pm, history and parks, no alcohol, we'll take the metro.",
        "checks": PLAN_BASICS + [no_bars, min_stops(2), prefs_field("transport", "public"), prefs_field("group_size", 4)],
    },
    "no_alcohol_nightlife": {
        "input": "Pune, ₹2500, 6pm to 11pm, nightlife and music but I don't drink alcohol, with friends.",
        "checks": PLAN_BASICS + [no_bars, within_budget(1.1)],
    },
    "area_walk": {
        "input": "Bangalore, around Indiranagar, ₹1200, free 4pm-9pm, coffee, books and a quiet dinner, happy to walk.",
        "checks": PLAN_BASICS + [within_budget(1.1), prefs_field("transport", "walk")],
    },
}


def run_one(name: str, spec: dict, settings) -> dict:
    ctx = ToolContext(saturday=next_saturday())
    msgs = new_conversation(ctx)
    msgs.append({"role": "user", "content": spec["input"]})
    tools_called: list[str] = []
    t0 = time.time()
    out = run_agent(settings, ctx, msgs, lambda e: tools_called.append(e["name"]) if e["type"] == "tool_end" else None)
    secs = time.time() - t0
    results = {}
    for chk in spec["checks"]:
        try:
            results[chk.__name__] = bool(chk(out, ctx))
        except Exception:
            results[chk.__name__] = False
    u = out.get("usage") or {}
    return {
        "scenario": name, "outcome": out["type"], "passed": sum(results.values()), "total": len(results), "checks": results,
        "secs": round(secs, 1), "llm_calls": u.get("llm_calls", 0),
        "tokens": u.get("prompt_tokens", 0) + u.get("completion_tokens", 0), "tools": tools_called,
        "model": out.get("model"), "error": out.get("message") if out["type"] == "error" else None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="scenario names")
    ap.add_argument("--model", help="override LLM_MODEL")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--pause", type=float, default=8.0, help="seconds between scenarios (free-tier rate limits)")
    args = ap.parse_args()

    settings = load_settings()
    if not settings.api_key:
        sys.exit("Set LLM_API_KEY (env) or add it to .streamlit/secrets.toml")
    if args.model:
        settings = replace(settings, model=args.model)

    names = args.only or list(SCENARIOS)
    rows = []
    for r in range(args.repeat):
        for n in names:
            row = run_one(n, SCENARIOS[n], settings)
            rows.append(row)
            failed = [k for k, v in row["checks"].items() if not v]
            print(f"{'✅' if not failed else '❌'} {n:22s} {row['outcome']:8s} {row['passed']}/{row['total']}  {row['secs']:5.1f}s  "
                  f"{row['tokens']:>6} tok  {row['llm_calls']} calls  {row['model']}" + (f"  FAILED: {', '.join(failed)}" if failed else "")
                  + (f"  ERROR: {row['error']}" if row["error"] else ""))
            time.sleep(args.pause)

    total_checks = sum(r["total"] for r in rows)
    passed_checks = sum(r["passed"] for r in rows)
    clean = sum(1 for r in rows if r["passed"] == r["total"])
    summary = (f"**{clean}/{len(rows)} scenarios fully passed · {passed_checks}/{total_checks} checks · "
               f"median {sorted(r['secs'] for r in rows)[len(rows) // 2]}s · model `{settings.model}`**")
    print("\n" + summary.replace("**", ""))

    md = ["# Eval results", "", f"_{time.strftime('%Y-%m-%d %H:%M')}_", "", summary, "",
          "| Scenario | Outcome | Checks | Time | Tokens | LLM calls | Failed checks |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        failed = ", ".join(k for k, v in r["checks"].items() if not v) or "—"
        md.append(f"| {r['scenario']} | {r['outcome']} | {r['passed']}/{r['total']} | {r['secs']}s | {r['tokens']:,} | {r['llm_calls']} | {failed} |")
    (ROOT / "evals" / "results.md").write_text("\n".join(md) + "\n")
    (ROOT / "evals" / "last_run.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    print("wrote evals/results.md")


if __name__ == "__main__":
    main()
