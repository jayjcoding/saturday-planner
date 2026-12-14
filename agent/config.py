"""Runtime settings. Read from Streamlit secrets first, then environment variables.

Any OpenAI-compatible provider works: set LLM_BASE_URL / LLM_API_KEY / LLM_MODEL.
  Groq (default):  https://api.groq.com/openai/v1
  OpenRouter:      https://openrouter.ai/api/v1
"""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "openai/gpt-oss-120b"
USER_AGENT = "saturday-planner-demo/1.0"


def _get(name: str, default: str | None = None) -> str | None:
    try:
        import streamlit as st

        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:
        pass
    return os.environ.get(name, default)


PROVIDERS = {
    "Groq": ("https://api.groq.com/openai/v1", DEFAULT_MODEL),
    "OpenRouter": ("https://openrouter.ai/api/v1", "openai/gpt-oss-120b"),
    "OpenAI": ("https://api.openai.com/v1", "gpt-4.1-mini"),
}


@dataclass(frozen=True)
class Settings:
    api_key: str | None
    base_url: str
    model: str
    tavily_api_key: str | None = None
    byok: bool = False  # key supplied by the visitor in the UI

    @property
    def provider_name(self) -> str:
        if "groq" in self.base_url:
            return "Groq"
        if "openrouter" in self.base_url:
            return "OpenRouter"
        return self.base_url


def load_settings(override: dict | None = None) -> Settings:
    """Server config, optionally overridden by a visitor's own key (bring-your-own-key)."""
    base = Settings(
        api_key=_get("LLM_API_KEY") or _get("GROQ_API_KEY"),
        base_url=_get("LLM_BASE_URL", DEFAULT_BASE_URL) or DEFAULT_BASE_URL,
        model=_get("LLM_MODEL", DEFAULT_MODEL) or DEFAULT_MODEL,
        tavily_api_key=_get("TAVILY_API_KEY"),
    )
    if override and override.get("api_key"):
        return Settings(
            api_key=override["api_key"],
            base_url=override.get("base_url") or base.base_url,
            model=override.get("model") or base.model,
            tavily_api_key=override.get("tavily_api_key") or base.tavily_api_key,
            byok=True,
        )
    if override and override.get("tavily_api_key"):
        return Settings(base.api_key, base.base_url, base.model, override["tavily_api_key"])
    return base
