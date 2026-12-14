from agent import loop
from agent.config import Settings
from agent.geo import next_saturday
from agent.tools import ToolContext
from conftest import ScriptedModel

SETTINGS = Settings(api_key="test", base_url="https://api.groq.com/openai/v1", model="fake")


def run(monkeypatch, text, model_factory=ScriptedModel):
    ctx = ToolContext(saturday=next_saturday())
    model = model_factory(lambda: ctx)
    monkeypatch.setattr(loop, "_call_model", model)
    msgs = loop.new_conversation(ctx)
    msgs.append({"role": "user", "content": text})
    events = []
    out = loop.run_agent(SETTINGS, ctx, msgs, events.append)
    return out, events, msgs, ctx


def test_full_plan_with_rejection_and_fallback(offline, monkeypatch):
    out, events, msgs, _ = run(monkeypatch, "Bangalore, 2000, 3-7pm, tired, walks, vegetarian")
    assert out["type"] == "plan", out
    plan = out["plan"]
    assert plan["title"] == "Easy veg Saturday"
    assert all(i["why_it_fits"] for i in plan["items"])
    assert plan["sources"] == ["fallback"]               # OSM was down -> curated data
    assert plan["weather"]["sunset"] == "18:00"
    names = [e["name"] for e in events if e["type"] == "tool_end"]
    assert names.count("submit_final_plan") == 2          # first submission bounced by validation
    assert any(e["type"] == "tool_end" and e["error"] for e in events)
    # every assistant tool call has a matching tool message (valid OpenAI transcript)
    ids = [c["id"] for m in msgs if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    assert ids == [m["tool_call_id"] for m in msgs if m["role"] == "tool"]


def test_unknown_city_asks_question(offline, monkeypatch):
    out, _, msgs, ctx = run(monkeypatch, "Plan my Saturday in Zorblaxia")
    assert out["type"] == "clarify" and out["options"] == ["Bangalore", "Mumbai"]
    # answer and continue the same conversation
    msgs.append({"role": "user", "content": "Bangalore"})
    out2 = loop.run_agent(SETTINGS, ctx, msgs, lambda e: None)
    assert out2["type"] == "plan"


def test_missing_key_is_graceful():
    ctx = ToolContext(saturday=next_saturday())
    out = loop.run_agent(Settings(api_key=None, base_url="x", model="m"), ctx, [], lambda e: None)
    assert out["type"] == "error" and "API key" in out["message"]
