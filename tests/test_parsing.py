from agent.planning import saturday_hours
from agent.tools import _parse_budget, _parse_time


def test_budget():
    assert _parse_budget("2k") == 2000
    assert _parse_budget("₹1,500") == 1500
    assert _parse_budget("only ₹150") == 150
    assert _parse_budget("cheap") == 800
    assert _parse_budget(None) is None


def test_time():
    assert _parse_time("4 hours", None) == ("15:00", 240, False)
    assert _parse_time("2pm-7pm", None)[:2] == ("14:00", 300)
    assert _parse_time("15:00-19:00", None)[:2] == ("15:00", 240)
    assert _parse_time("10am to 4pm", None)[:2] == ("10:00", 360)
    assert _parse_time("free after 3pm", None)[0] == "15:00"
    assert _parse_time("", None)[2] is True  # defaulted


def test_opening_hours():
    assert saturday_hours("24/7") == [(0, 1440)]
    assert saturday_hours("Mo-Su 12:30-16:00, 19:00-23:00") == [(750, 960), (1140, 1380)]
    assert saturday_hours("Mo-Fr 09:00-18:00; Sa 10:00-14:00") == [(600, 840)]
    assert saturday_hours("Mo-Fr 09:00-17:00") == []          # closed Saturday
    assert saturday_hours("Tu-Su 10:00-17:00; Mo off") == [(600, 1020)]
    assert saturday_hours("sunrise-sunset") is None           # unknown


def _prefs(**args):
    from agent.geo import next_saturday
    from agent.tools import ToolContext, parse_preferences

    return parse_preferences(ToolContext(saturday=next_saturday()), {"available_time": "3pm-7pm", **args})["result"]


def test_group_budget_is_per_person_unless_it_says_total(offline):
    each = _prefs(city="Bangalore", budget="1500 each", group_size=2)
    assert each["budget_inr"] == 3000 and each["budget_basis"] == "per_person"
    assert any("₹1500 per person × 2 people = ₹3000" in a for a in each["assumptions"])
    total = _prefs(city="Bangalore", budget="₹4000 total", group_size=4)
    assert total["budget_inr"] == 4000 and total["budget_basis"] == "total"
    unclear = _prefs(city="Bangalore", budget="2000", group_size=3)  # like the form, which says "per person"
    assert unclear["budget_inr"] == 6000
    told = _prefs(city="Bangalore", budget="5000", group_size=2, budget_basis="total")
    assert told["budget_inr"] == 5000
    solo = _prefs(city="Bangalore", budget="1500 each")
    assert solo["budget_inr"] == 1500 and solo["budget_basis"] is None


def test_validate_plan_tells_the_model_to_submit_after_three_checks(offline):
    from agent.geo import next_saturday
    from agent.tools import ToolContext, get_activity_options, parse_preferences, validate_plan

    ctx = ToolContext(saturday=next_saturday())
    parse_preferences(ctx, {"city": "Bangalore", "budget": "2000", "available_time": "3pm-7pm"})
    get_activity_options(ctx, {"interests": ["walks"]})
    pid = next(iter(ctx.places))
    items = [{"place_id": pid, "title": "Walk", "start": "15:00", "end": "16:00"}]
    outs = [validate_plan(ctx, {"items": items})["result"] for _ in range(3)]
    assert "next_step" not in outs[0] and "next_step" not in outs[1]
    assert "submit_final_plan" in outs[2]["next_step"]


def test_opening_hours_with_holidays_and_open_ended_times():
    assert saturday_hours("Mo-Su,PH 08:00-22:00") == [(480, 1320)]   # was read as closed
    assert saturday_hours("Mo-Su,PH 11:00+") == [(660, 1440)]        # "+" = open-ended, was read as closed
    assert saturday_hours("Mo-Sa 10:00-21:00; Su,PH off") == [(600, 1260)]
    assert saturday_hours("Mo-Fr 09:00-17:00; PH off") == []         # still closed on Saturday
    assert saturday_hours("Sa sunrise-sunset") is None               # unreadable = unknown, never "closed"
    assert saturday_hours('Mo-Su 10:00-22:00 "by appointment"') is None


def test_opening_hours_with_commas_between_rules():
    # OSM also separates rules with ", " (found in a live Kolkata run: Victoria Memorial was read as closed)
    assert saturday_hours("Tu-Fr 10:00-18:00, Sa-Su 10:00-20:00, PH closed") == [(600, 1200)]
    assert saturday_hours("Mo-Sa 09:00-17:00, Su off") == [(540, 1020)]       # was "unknown"
    assert saturday_hours("Mo-Fr 09:00-17:00, Sa off") == []
    assert saturday_hours("Sa,Su 10:00-13:00,14:00-18:00") == [(600, 780), (840, 1080)]  # commas inside lists stay


def test_restated_assumptions_are_not_shown_twice():
    from agent.tools import _merge_assumptions

    ours = ["Budget read as ₹1500 per person × 2 people = ₹3000 in total."]
    merged = _merge_assumptions(ours, ["Budget read as ₹1500 per person × 2 = ₹3000 total.", "Kept ₹300 of the budget spare.", "Autos throughout."])
    assert merged == ours + ["Kept ₹300 of the budget spare.", "Autos throughout."]
