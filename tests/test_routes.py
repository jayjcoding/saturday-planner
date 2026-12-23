"""Multi-key / multi-provider fallback chain."""
import httpx
import openai

from agent import config, loop
from agent.config import Settings
from agent.geo import next_saturday
from agent.tools import ToolContext
from conftest import ScriptedModel

GROQ = "https://api.groq.com/openai/v1"


def _err(cls, status, msg="x"):
    return cls(msg, response=httpx.Response(status, request=httpx.Request("POST", "https://x")), body=None)


def test_route_order_rotates_keys_before_models_then_extra_providers():
    s = Settings("k1", GROQ, "big", fallback_models=("small",), extra_keys=("k2",),
                 extra_providers=((config.OPENROUTER_URL, ("or",), ("free-a",)),))
    assert [(r.api_key, r.model) for r in s.routes] == [("k1", "big"), ("k2", "big"), ("k1", "small"), ("k2", "small"), ("or", "free-a")]
    assert "key 2" in s.routes[1].label and "or" not in s.routes[4].label  # labels never contain keys


def test_load_settings_collects_numbered_keys_and_openrouter(monkeypatch):
    env = {"LLM_API_KEY": "gsk_a", "GROK_API_KEY_2": "gsk_b", "GROQ_API_KEY_3": "gsk_a", "GROQ_API_KEY_BACKUP": "gsk_c",
           "OPENROUTER_API_KEY": "sk-or-x", "OPENROUTER_API_KEY_BACKUP": "sk-or-y"}
    monkeypatch.setattr(config, "_get", lambda n, d=None: env.get(n, d))
    s = config.load_settings()
    assert sorted(s.keys) == ["gsk_a", "gsk_b", "gsk_c"]  # deduped, _BACKUP picked up
    assert s.extra_providers[0][:2] == (config.OPENROUTER_URL, ("sk-or-x", "sk-or-y")) and s.extra_providers[0][2]
    only_or = {"OPENROUTER_API_KEY": "sk-or-x"}
    monkeypatch.setattr(config, "_get", lambda n, d=None: only_or.get(n, d))
    s = config.load_settings()
    assert s.api_key == "sk-or-x" and s.base_url == config.OPENROUTER_URL


def _run(monkeypatch, offline, settings, fail):
    ctx = ToolContext(saturday=next_saturday())
    scripted = ScriptedModel(lambda: ctx)
    seen = []

    def call(client, st, messages, tools):
        seen.append((st.api_key, st.model))
        exc = fail(st)
        if exc:
            raise exc
        return scripted(client, st, messages, tools)

    monkeypatch.setattr(loop, "_call_model", call)
    msgs = loop.new_conversation(ctx)
    msgs.append({"role": "user", "content": "Bangalore"})
    events = []
    out = loop.run_agent(settings, ctx, msgs, events.append)
    return out, seen, events


def test_bad_key_falls_through_to_second_key(offline, monkeypatch):
    s = Settings("bad", GROQ, "big", extra_keys=("good",))
    out, seen, events = _run(monkeypatch, offline, s, lambda st: _err(openai.AuthenticationError, 401) if st.api_key == "bad" else None)
    assert out["type"] == "plan" and seen[0][0] == "bad" and {k for k, _ in seen[1:]} == {"good"}
    assert not any("bad" in e.get("text", "") for e in events if e["type"] in ("warn", "recovered"))


def test_retired_model_is_skipped_on_every_key(offline, monkeypatch):
    s = Settings("k1", GROQ, "gone", fallback_models=("ok",), extra_keys=("k2",))
    out, seen, _ = _run(monkeypatch, offline, s, lambda st: _err(openai.NotFoundError, 404) if st.model == "gone" else None)
    assert out["type"] == "plan" and seen[0] == ("k1", "gone") and all(m == "ok" for _, m in seen[1:])


def test_all_rate_limited_then_openrouter(offline, monkeypatch):
    s = Settings("k1", GROQ, "big", extra_keys=("k2",), extra_providers=((config.OPENROUTER_URL, ("or",), ("free",)),))
    out, seen, _ = _run(monkeypatch, offline, s, lambda st: _err(openai.RateLimitError, 429) if st.api_key != "or" else None)
    assert out["type"] == "plan" and seen[:2] == [("k1", "big"), ("k2", "big")] and out["model"] == "free"
    assert "OpenRouter" in out["route"]


def test_everything_rate_limited_gives_friendly_error(offline, monkeypatch):
    s = Settings("k1", GROQ, "big", extra_keys=("k2",))
    out, _, _ = _run(monkeypatch, offline, s, lambda st: _err(openai.RateLimitError, 429))
    assert out["type"] == "error" and "rate-limited" in out["message"]


def test_optional_tool_params_accept_null():
    from agent.tools import tool_schemas

    ctx = ToolContext(saturday=next_saturday())
    pp = next(t for t in tool_schemas(ctx) if t["function"]["name"] == "parse_preferences")["function"]["parameters"]
    req = set(pp.get("required", []))
    assert all(("null" in p["type"]) != (k in req) for k, p in pp["properties"].items() if "type" in p)


def test_old_drafts_are_stubbed_out():
    msgs = [{"role": "assistant", "tool_calls": [{"id": str(i), "type": "function", "function": {"name": "submit_final_plan", "arguments": '{"items":[1,2,3]}'}}]} for i in range(3)]
    loop._shrink_old_drafts(msgs)
    args = [m["tool_calls"][0]["function"]["arguments"] for m in msgs]
    assert args[:2] == ['{"_omitted":"earlier draft"}'] * 2 and args[2] == '{"items":[1,2,3]}'


def test_request_too_large_moves_to_another_model(offline, monkeypatch):
    s = Settings("k1", GROQ, "big", fallback_models=("small",))
    out, seen, _ = _run(monkeypatch, offline, s, lambda st: _err(openai.APIStatusError, 413) if st.model == "big" else None)
    assert out["type"] == "plan" and seen[0][1] == "big" and all(m == "small" for _, m in seen[1:])


def test_malformed_tool_call_retries_then_switches(offline, monkeypatch):
    s = Settings("k1", GROQ, "flaky", fallback_models=("ok",))
    out, seen, _ = _run(monkeypatch, offline, s, lambda st: _err(openai.BadRequestError, 400, "Tool call validation failed: bad args") if st.model == "flaky" else None)
    assert out["type"] == "plan" and [m for _, m in seen[:3]] == ["flaky"] * 3 and seen[3][1] == "ok"


def test_rate_limited_route_is_skipped_by_the_next_run(offline, monkeypatch):
    s = Settings("k1", GROQ, "big", fallback_models=("small",))
    _run(monkeypatch, offline, s, lambda st: _err(openai.RateLimitError, 429) if st.model == "big" else None)
    out, seen, _ = _run(monkeypatch, offline, s, lambda st: None)
    assert seen[0][1] == "small"  # still cooling down from the previous run


def test_deepseek_is_primary_with_groq_and_openrouter_behind_it(monkeypatch):
    env = {"DEEPSEEK_API_KEY": "sk-ds", "LLM_API_KEY": "gsk_a", "OPENROUTER_API_KEY": "sk-or-x"}
    monkeypatch.setattr(config, "_get", lambda n, d=None: env.get(n, d))
    s = config.load_settings()
    providers = [r.provider for r in s.routes]
    assert s.routes[0].model == "deepseek-flash" and s.routes[0].base_url == config.DEEPSEEK_URL
    assert providers[0] == "DeepSeek" and providers.index("Groq") < providers.index("OpenRouter")
    assert [r.model for r in s.routes if r.provider == "Groq"] == [config.DEFAULT_MODEL, *config._split(config.DEFAULT_FALLBACKS)]
    env["LLM_PRIMARY"] = "groq"
    providers = [r.provider for r in config.load_settings().routes]
    assert providers[0] == "Groq" and providers.index("DeepSeek") < providers.index("OpenRouter")
    only_ds = {"DEEPSEEK_API_KEY": "sk-ds"}
    monkeypatch.setattr(config, "_get", lambda n, d=None: only_ds.get(n, d))
    assert [r.provider for r in config.load_settings().routes] == ["DeepSeek"]


def test_deepseek_requests_turn_thinking_off():
    sent = {}

    class Fake:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    sent.update(kw)

    loop._call_model(Fake, Settings("k", config.DEEPSEEK_URL, "deepseek-flash"), [{"role": "user", "content": "hi"}], [])
    assert sent["extra_body"] == {"thinking": {"type": "disabled"}}
    loop._call_model(Fake, Settings("k", GROQ, "m"), [{"role": "user", "content": "hi"}], [])
    assert sent["extra_body"] is None


def test_out_of_credit_key_moves_to_the_next_provider(offline, monkeypatch):
    s = Settings("ds", config.DEEPSEEK_URL, "deepseek-flash", extra_providers=((GROQ, ("gsk",), ("big",)),))
    out, seen, events = _run(monkeypatch, offline, s, lambda st: _err(openai.APIStatusError, 402) if st.api_key == "ds" else None)
    assert out["type"] == "plan" and seen[0] == ("ds", "deepseek-flash") and {k for k, _ in seen[1:]} == {"gsk"}
    assert any(e["type"] == "recovered" and "out of credit" in e["text"] for e in events)
