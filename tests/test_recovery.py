"""Recovering from malformed tool calls instead of failing the run."""
import json

import httpx
import openai

from agent import loop
from agent.config import Settings
from agent.geo import next_saturday
from agent.tools import ToolContext
from conftest import ScriptedModel, reply, tool_call

GROQ = "https://api.groq.com/openai/v1"
PREFS = {"city": "Bangalore", "budget": "2000", "available_time": "15:00-19:00", "mood": "tired", "interests": ["walks"], "constraints": ["vegetarian"]}


def _tool_use_failed(generation: str):
    resp = httpx.Response(400, request=httpx.Request("POST", "https://x"))
    return openai.BadRequestError("Error code: 400 - tool_use_failed", response=resp,
                                  body={"code": "tool_use_failed", "failed_generation": generation})


def test_salvage_reads_the_formats_open_models_produce():
    for gen in [
        f'<function=parse_preferences>{json.dumps(PREFS)}</function>',
        f'<function=parse_preferences{json.dumps(PREFS)}</function>',
        json.dumps({"name": "parse_preferences", "arguments": PREFS}),
        json.dumps([{"name": "functions.parse_preferences", "parameters": PREFS}]),
        json.dumps({"tool_calls": [{"function": {"name": "parse_preferences", "arguments": json.dumps(PREFS)}}]}),
    ]:
        calls = loop._salvage_calls(_tool_use_failed(gen))
        assert [c.function.name for c in calls] == ["parse_preferences"], gen
        assert json.loads(calls[0].function.arguments)["city"] == "Bangalore"
    two = '<function=get_weather>{"city": "Pune"}</function> <function=get_food_options>{}</function>'
    assert [c.function.name for c in loop._salvage_calls(_tool_use_failed(two))] == ["get_weather", "get_food_options"]
    assert loop._salvage_calls(_tool_use_failed("<function=delete_everything>{}</function>")) == []  # unknown tools are never run
    assert loop._salvage_calls(_tool_use_failed("I think the plan is nice")) == []


def test_lenient_args_and_tool_names():
    assert loop._parse_args('```json\n{"city": "Pune",}\n```') == {"city": "Pune"}
    assert loop._parse_args(json.dumps(json.dumps({"city": "Pune"}))) == {"city": "Pune"}  # double-encoded
    assert loop._parse_args("") == {}
    assert loop._norm_name("get_weather<|channel|>commentary") == "get_weather"
    assert loop._norm_name("functions.submit_final_plan") == "submit_final_plan"


def _run(monkeypatch, fail_first):
    ctx = ToolContext(saturday=next_saturday())
    scripted = ScriptedModel(lambda: ctx)
    sent = []

    def call(client, st, messages, tools):
        sent.append([m.get("content") for m in messages])
        if len(sent) == 1:
            raise fail_first
        return scripted(client, st, messages, tools)

    monkeypatch.setattr(loop, "_call_model", call)
    msgs = loop.new_conversation(ctx)
    msgs.append({"role": "user", "content": "Bangalore"})
    events = []
    out = loop.run_agent(Settings("k", GROQ, "m"), ctx, msgs, events.append)
    return out, sent, events, msgs


def test_malformed_call_is_repaired_without_another_request(offline, monkeypatch):
    out, sent, events, _ = _run(monkeypatch, _tool_use_failed(f"<function=parse_preferences>{json.dumps(PREFS)}</function>"))
    assert out["type"] == "plan"
    assert any(e["type"] == "recovered" and "repaired" in e["text"] for e in events)
    first_tool = next(e for e in events if e["type"] == "tool_end")
    assert first_tool["name"] == "parse_preferences" and not first_tool["error"]


def test_unrepairable_call_retries_once_with_a_hint_that_is_not_kept(offline, monkeypatch):
    out, sent, events, msgs = _run(monkeypatch, _tool_use_failed("garbled"))
    assert out["type"] == "plan"
    assert "malformed" in (sent[1][-1] or "")  # the retry carried a correction
    assert not any("malformed" in str(m.get("content")) for m in msgs)  # but it isn't stored in the conversation


def test_rejected_draft_is_reported_as_a_revision_not_an_error(offline, monkeypatch):
    _, _, events, _ = _run(monkeypatch, _tool_use_failed(f"<function=parse_preferences>{json.dumps(PREFS)}</function>"))
    subs = [e for e in events if e["type"] == "tool_end" and e["name"] == "submit_final_plan"]
    assert subs[0]["error"] == "rejected" and "sent the draft back" in subs[0]["summary"]
    assert subs[-1]["error"] is False


def test_prose_reply_twice_hands_over_to_another_model(offline, monkeypatch):
    ctx = ToolContext(saturday=next_saturday())
    scripted = ScriptedModel(lambda: ctx)
    seen = []

    def call(client, st, messages, tools):
        seen.append(st.model)
        if st.model == "chatty":
            return reply([], content="Sure! Here's a lovely plan: go to a park.")
        return scripted(client, st, messages, tools)

    monkeypatch.setattr(loop, "_call_model", call)
    msgs = loop.new_conversation(ctx)
    msgs.append({"role": "user", "content": "Bangalore"})
    out = loop.run_agent(Settings("k", GROQ, "chatty", fallback_models=("ok",)), ctx, msgs, lambda e: None)
    assert out["type"] == "plan" and seen[:2] == ["chatty", "chatty"] and "ok" in seen


def test_calls_without_ids_get_one(offline):
    calls = loop._normalize_calls([tool_call(1, "get_weather<|channel|>x", {})], turn=3)
    calls[0].id = None
    fixed = loop._normalize_calls(calls, turn=3)
    assert fixed[0].id == "call_3_0" and fixed[0].function.name == "get_weather"
