"""Group planning (agent/group.py): merging preferences, messy table input, and the fairness check."""
from __future__ import annotations

import math

import pytest

from agent import group
from agent.geo import next_saturday
from agent.tools import (PlanRejected, ToolContext, get_activity_options, get_food_options, parse_preferences,
                         submit_final_plan, validate_plan)

ROWS = [
    {"name": "Asha", "budget": 1500, "start": "15:00", "end": "21:00", "diet": "vegetarian", "interests": "books, coffee", "energy": "medium"},
    {"name": "Ravi", "budget": 800, "start": "16:00", "end": "22:00", "diet": "", "interests": "walks, street food", "energy": "low"},
    {"name": "Meera", "budget": 2000, "start": "14:00", "end": "20:00", "diet": "", "interests": "art, walks", "energy": "high"},
]


def test_merge_rules():
    members = group.clean_members(ROWS)
    m = group.merge(members)
    p = m["prefs"]
    assert m["conflict"] is None
    assert p["budget"] == "800 each" and p["group_size"] == 3                 # lowest budget
    assert p["available_time"] == "16:00-20:00" and p["start_time"] == "16:00"  # when everyone is free
    assert p["constraints"] == ["vegetarian"]                                 # Asha's diet applies to all
    assert p["interests"][0] == "walks"                                       # shared first (2 of 3)
    assert {"books", "art"} <= set(p["interests"])                            # everyone's first pick kept
    assert p["mood"].startswith("tired")                                      # Ravi's low energy sets the pace
    notes = " ".join(m["notes"])
    assert "lowest (Ravi)" in notes and "Meera leaves at 20:00" in notes and "because of Asha" in notes


def test_no_shared_hour_is_a_conflict():
    m = group.merge(group.clean_members([{"name": "A", "start": "10:00", "end": "13:00"},
                                         {"name": "B", "start": "12:30", "end": "18:00"}]))
    assert m["conflict"] and "B is free from 12:30" in m["conflict"] and "A has to leave by 13:00" in m["conflict"]
    assert group.merge(group.clean_members(ROWS[:1]))["conflict"] == "Add at least two people."


def test_messy_table_rows():
    rows = [{"name": "  Asha  ", "budget": math.nan, "start": None, "end": "25:99", "diet": math.nan, "interests": math.nan},
            {"name": "asha", "budget": "1200", "start": "18:00:00", "end": "21:00:00", "diet": "vegan", "interests": ["Coffee", ""]},
            {"name": math.nan, "budget": 500}, {"name": None}, {"name": ""}]
    ms = group.clean_members(rows)
    assert [m["name"] for m in ms] == ["Asha", "asha 2"]                      # blank rows dropped, duplicate renamed
    assert ms[0]["budget"] == 0 and ms[0]["start"] == "10:00" and ms[0]["end"] == "22:00" and ms[0]["interests"] == []
    assert ms[1]["start"] == "18:00" and ms[1]["constraints"] == ["vegan"] and ms[1]["interests"] == ["coffee"]


def test_request_message_names_everyone():
    members = group.clean_members(ROWS)
    msg = group.request_message(members, group.merge(members), {"city": "Bangalore", "area": None})
    assert '"city": "Bangalore"' in msg and "Asha" in msg and "Ravi" in msg and "for_members" in msg


def _items(**tags):
    return [
        {"place_id": None, "title": "Bookshop browse", "start": "16:00", "end": "17:00", "why_it_fits": "Asha loves books", "for_members": tags.get("a", ["Asha"])},
        {"place_id": None, "title": "Park walk", "start": "17:15", "end": "18:15", "why_it_fits": "an easy walk", "for_members": tags.get("b", ["Ravi", "Meera"])},
        {"place_id": None, "title": "Dinner", "start": "18:30", "end": "19:30", "why_it_fits": "veg dinner", "for_members": tags.get("c", ["everyone"])},
    ]


def test_fairness():
    members = group.clean_members(ROWS)
    assert group.fairness(_items(), members) == ([], [])
    fails, _ = group.fairness(_items(a=[], b=["Ravi"]), members)                  # Asha and Meera only have dinner
    assert any("None of Asha's stops" in f for f in fails) and any("None of Meera's stops" in f for f in fails)
    fails, _ = group.fairness([dict(i, for_members=["everyone"]) for i in _items()][2:], members)
    assert len(fails) == 3                                                        # "everyone" on dinner alone isn't enough
    fails, warns = group.fairness(_items(c=["everyone", "Bob"]), members)
    assert not fails and "'Bob', who isn't in the group" in warns[0]
    fails, _ = group.fairness([dict(i, for_members=[]) for i in _items()], members)
    assert len(fails) == 3 and "Nothing in the plan is tagged for Asha" in fails[0]


def test_fairness_matches_place_category():
    members = group.clean_members([{"name": "A", "interests": "art"}, {"name": "B", "interests": "walks"}])
    places = {"g1": {"category": "gallery"}, "p1": {"category": "park"}}
    items = [{"place_id": "g1", "title": "Stop 1", "why_it_fits": "x", "for_members": ["A"]},
             {"place_id": "p1", "title": "Stop 2", "why_it_fits": "y", "for_members": ["B"]}]
    assert group.fairness(items, members, places) == ([], [])


def test_submit_rejects_a_plan_that_leaves_someone_out(offline):
    members = group.clean_members(ROWS)
    ctx = ToolContext(saturday=next_saturday(), members=members, group_notes=group.merge(members)["notes"])
    parse_preferences(ctx, {"city": "Bangalore", "budget": "800 each", "available_time": "16:00-20:00", "group_size": 3,
                            "constraints": ["vegetarian"], "interests": ["walks", "books", "art"]})
    get_activity_options(ctx, {"interests": ["walks"]})
    get_food_options(ctx, {})
    park = next(p for p in ctx.places.values() if p["category"] == "park")
    veg = next(p for p in ctx.places.values() if p.get("veg") == "veg_only")
    items = [
        {"place_id": park["id"], "title": "Park walk", "start": "16:00", "end": "17:00", "why_it_fits": "an easy walk", "for_members": ["Ravi"]},
        {"place_id": veg["id"], "title": "Veg dinner", "start": "17:30", "end": "18:30", "why_it_fits": "pure veg", "for_members": ["everyone"]},
    ]
    args = {"title": "T", "summary": "S", "items": items, "tradeoffs": [], "plan_b": {"if": "rain", "then": "cafe"}}
    assert not validate_plan(ctx, {"items": items})["result"]["ok"]
    with pytest.raises(PlanRejected, match="Asha"):
        submit_final_plan(ctx, args)
    items[0]["for_members"] = ["Ravi", "Meera"]
    items[1]["why_it_fits"] = "pure veg, and Asha can grab a coffee"
    plan = submit_final_plan(ctx, args)["result"]
    assert [m["name"] for m in plan["members"]] == ["Asha", "Ravi", "Meera"] and plan["group_notes"]
    assert plan["items"][0]["for_members"] == ["Ravi", "Meera"]
    assert plan["budget_inr"] == 2400                                             # ₹800 each × 3
