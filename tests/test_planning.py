from agent import planning

PARK = {"id": "a", "name": "Park", "category": "park", "lat": 12.97, "lon": 77.59, "est_cost_inr": 0, "crowd": "low", "outdoor": True}
FAR = {"id": "b", "name": "Far Cafe", "category": "cafe", "lat": 13.20, "lon": 77.70, "est_cost_inr": 300, "crowd": "low", "outdoor": False, "veg": "veg_only"}
NEAR = {"id": "c", "name": "Near Cafe", "category": "cafe", "lat": 12.975, "lon": 77.595, "est_cost_inr": 300, "crowd": "high", "outdoor": False,
        "veg": "meat_focused", "cuisine": "bbq", "opening_hours": "Mo-Su 19:00-23:00"}
PLACES = {p["id"]: p for p in (PARK, FAR, NEAR)}
PREFS = {"start_time": "15:00", "available_minutes": 240, "budget_inr": 1000, "constraints": ["vegetarian", "avoid_crowds"], "group_size": 1}


def item(pid, s, e):
    return {"place_id": pid, "title": pid, "start": s, "end": e}


def test_valid_plan_passes():
    v = planning.validate([item("a", "15:00", "16:00")], PLACES, PREFS, None)
    assert v["ok"], v


def test_too_far_and_outside_window():
    v = planning.validate([item("a", "15:00", "16:00"), item("b", "16:10", "20:00")], PLACES, PREFS, None)
    joined = " ".join(v["fails"])
    assert "Too far" in joined and "past the available window" in joined


def test_constraints_and_hours():
    v = planning.validate([item("a", "15:00", "16:00"), item("c", "16:10", "17:00")], PLACES, PREFS, None)
    joined = " ".join(v["fails"])
    assert "meat-focused" in joined and "crowded" in joined and "not open" in joined


def test_unknown_place_id_rejected():
    v = planning.validate([item("zzz", "15:00", "16:00")], PLACES, PREFS, None)
    assert not v["ok"] and "Unknown place_id" in v["fails"][0]


def test_transport_modes():
    assert planning.travel_leg(PARK, FAR, "public")["mode"] == "metro/bus"
    assert planning.travel_leg(PARK, FAR, "own")["mode"] == "drive"
    assert planning.travel_leg(PARK, NEAR, "walk")["mode"] == "walk"


def test_budget_over():
    prefs = dict(PREFS, budget_inr=100, constraints=[])
    v = planning.validate([item("a", "15:00", "16:00"), item("b", "17:00", "18:00")], PLACES, prefs, None)
    assert any("over the" in f for f in v["fails"])
