"""Streamlit UI smoke tests with the scripted model (no network)."""
from pathlib import Path

import agent.tools as T
from agent import loop
from conftest import ScriptedModel
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def _patch_model(monkeypatch):
    holder = {}
    orig = T.ToolContext.__init__

    def init(self, *a, **k):
        orig(self, *a, **k)
        holder["ctx"] = self
        holder["model"] = ScriptedModel(lambda: holder["ctx"])

    monkeypatch.setattr(T.ToolContext, "__init__", init)
    monkeypatch.setattr(loop, "_call_model", lambda *a: holder["model"](*a))


def test_app_renders_plan_and_refines(offline, monkeypatch):
    _patch_model(monkeypatch)
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["LLM_API_KEY"] = "test"
    at.run()
    assert not at.exception
    [b for b in at.button if "Brief example" in b.label][0].click().run()
    assert not at.exception, at.exception
    assert any("Easy veg Saturday" in m.value for m in at.markdown)
    assert any(m.label == "Est. cost" for m in at.metric)
    # refine -> second version
    [b for b in at.button if "Make it cheaper" in b.label][0].click().run()
    assert not at.exception, at.exception
    assert any(s.label == "Plan versions" for s in at.get("button_group")) or len(at.session_state["plans"]) == 2


def test_app_without_key_shows_hint(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    from agent import config

    monkeypatch.setattr(config, "_get", lambda name, default=None: None if "KEY" in name else default)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert any("No LLM key" in w.value for w in at.warning)
