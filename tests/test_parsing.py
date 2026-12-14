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
