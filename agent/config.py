"""Runtime settings. Read from Streamlit secrets, then environment variables, then a local .env file.

Any OpenAI-compatible provider works: set LLM_BASE_URL / LLM_API_KEY / LLM_MODEL.
  Groq (default):  https://api.groq.com/openai/v1
  OpenRouter:      https://openrouter.ai/api/v1

Fallback chain (all optional), tried in this order when a call is rate-limited or fails:
  1. each primary key (LLM_API_KEY, LLM_API_KEY_2, LLM_API_KEY_3 …) on LLM_MODEL,
  2. the same keys on each LLM_FALLBACK_MODELS model,
  3. OpenRouter (OPENROUTER_API_KEY, models in OPENROUTER_MODELS),
  4. any other OpenAI-compatible provider (FALLBACK_BASE_URL + FALLBACK_API_KEY + FALLBACK_MODEL).
"""
from __future__ import annotations

import os
from pathlib import Path
from dataclasses import dataclass, replace

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "openai/gpt-oss-120b"
# Tried in order when the main model is rate-limited (free tiers limit tokens per model) or retired.
DEFAULT_FALLBACKS = "openai/gpt-oss-20b,qwen/qwen3.8-27b"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
# free OpenRouter models that support tool calling (Dec 2026); override with OPENROUTER_MODELS
DEFAULT_OPENROUTER_MODELS = "nvidia/nemotron-3-ultra-550b-a55b:free,meta/muse-ember-1.1:free,nvidia/nemotron-3.5-super-vl:free,z-ai/glm-5.3:free"
KEY_NAMES = ("LLM_API_KEY", "GROQ_API_KEY", "GROK_API_KEY")  # GROK_: common typo for Groq
USER_AGENT = "saturday-planner-demo/1.0"


_DOTENV: dict[str, str] = {}


def _load_dotenv(path: Path = Path(__file__).resolve().parent.parent / ".env"):
    """Minimal .env support (KEY=value lines). Real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        v = v.split(" #")[0].strip().strip('"').strip("'")
        _DOTENV[k] = v
        os.environ.setdefault(k, v)


_load_dotenv()


def _clean(val) -> str | None:
    """Treat empty values and the template placeholder ("gsk_...") as unset."""
    val = str(val).strip() if val is not None else ""
    return val if val and not val.endswith("...") else None


def _get(name: str, default: str | None = None) -> str | None:
    # Streamlit also copies secrets into os.environ, so filter both sources.
    try:
        import streamlit as st

        if name in st.secrets and _clean(st.secrets[name]):
            return _clean(st.secrets[name])
    except Exception:
        pass
    # Streamlit copies secrets (even blank template values) into os.environ, so also check .env directly.
    return _clean(os.environ.get(name)) or _clean(_DOTENV.get(name)) or default


PROVIDERS = {
    "Groq": ("https://api.groq.com/openai/v1", DEFAULT_MODEL),
    "OpenRouter": ("https://openrouter.ai/api/v1", "openai/gpt-oss-120b"),
    "OpenAI": ("https://api.openai.com/v1", "gpt-4.1-mini"),
}


def _split(v: str | None) -> tuple[str, ...]:
    return tuple(x.strip() for x in (v or "").split(",") if x.strip())


def _provider_name(url: str) -> str:
    for needle, name in (("groq", "Groq"), ("openrouter", "OpenRouter"), ("openai.com", "OpenAI"), ("cerebras", "Cerebras"),
                         ("googleapis", "Gemini"), ("together", "Together"), ("mistral", "Mistral")):
        if needle in url:
            return name
    return url.split("//")[-1].split("/")[0]


@dataclass(frozen=True)
class Route:
    """One concrete way to call an LLM: a key, an endpoint and a model."""
    api_key: str
    base_url: str
    model: str
    label: str  # shown in the trace, never contains the key

    @property
    def provider(self) -> str:
        return _provider_name(self.base_url)


@dataclass(frozen=True)
class Settings:
    api_key: str | None
    base_url: str
    model: str
    tavily_api_key: str | None = None
    byok: bool = False  # key supplied by the visitor in the UI
    fallback_models: tuple[str, ...] = ()
    extra_keys: tuple[str, ...] = ()  # more keys for the primary provider (ideally from separate accounts)
    extra_providers: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = ()  # (base_url, keys, models)

    @property
    def models(self) -> list[str]:
        return list(dict.fromkeys([self.model, *self.fallback_models]))

    @property
    def provider_name(self) -> str:
        return _provider_name(self.base_url)

    @property
    def keys(self) -> list[str]:
        return list(dict.fromkeys(k for k in (self.api_key, *self.extra_keys) if k))

    @property
    def routes(self) -> list[Route]:
        out: list[Route] = []
        keys = self.keys
        for m in self.models:
            for i, k in enumerate(keys):
                tag = f" key {i + 1}" if len(keys) > 1 else ""
                out.append(Route(k, self.base_url, m, f"{m} ({self.provider_name}{tag})"))
        for url, pkeys, models in self.extra_providers:
            for m in models:
                for i, k in enumerate(pkeys):
                    tag = f" key {i + 1}" if len(pkeys) > 1 else ""
                    out.append(Route(k, url, m, f"{m} ({_provider_name(url)}{tag})"))
        return out

    def describe(self) -> str:
        """Human summary of the chain for the sidebar."""
        bits = [f"{len(self.keys)} {self.provider_name} key{'s' if len(self.keys) != 1 else ''} × {len(self.models)} models"]
        bits += [f"{len(k)} {_provider_name(u)} key{'s' if len(k) != 1 else ''} × {len(m)} models" for u, k, m in self.extra_providers]
        return " → ".join(bits)


SUFFIXES = ("", *(f"_{i}" for i in range(2, 6)), "_BACKUP", "_BACKUP_2", "_BACKUP_3", "_FALLBACK")


def _keys(names: tuple[str, ...], list_name: str) -> list[str]:
    """NAME, NAME_2…NAME_5, NAME_BACKUP… plus a comma-separated list; deduped, order kept."""
    keys = list(_split(_get(list_name)))
    for name in names:
        keys += [_get(name + sfx) for sfx in SUFFIXES]
    return list(dict.fromkeys(k for k in keys if k))


def _primary_keys() -> list[str]:
    return _keys(KEY_NAMES, "LLM_API_KEYS")


def _extra_providers(primary_url: str) -> tuple:
    out = []
    if (ks := _keys(("OPENROUTER_API_KEY",), "OPENROUTER_API_KEYS")) and "openrouter" not in primary_url:
        out.append((OPENROUTER_URL, tuple(ks), _split(_get("OPENROUTER_MODELS", DEFAULT_OPENROUTER_MODELS))))
    if (k := _get("FALLBACK_API_KEY")) and (u := _get("FALLBACK_BASE_URL")) and (m := _split(_get("FALLBACK_MODEL"))):
        out.append((u, (k,), m))
    return tuple(out)


def load_settings(override: dict | None = None) -> Settings:
    """Server config, optionally overridden by a visitor's own key (bring-your-own-key)."""
    base_url = _get("LLM_BASE_URL", DEFAULT_BASE_URL) or DEFAULT_BASE_URL
    fallbacks = _get("LLM_FALLBACK_MODELS", DEFAULT_FALLBACKS if base_url == DEFAULT_BASE_URL else "") or ""
    keys = _primary_keys()
    if base_url == OPENROUTER_URL and not keys:
        keys = _keys(("OPENROUTER_API_KEY",), "OPENROUTER_API_KEYS")
    base = Settings(
        api_key=keys[0] if keys else None,
        base_url=base_url,
        model=_get("LLM_MODEL", DEFAULT_MODEL) or DEFAULT_MODEL,
        tavily_api_key=_get("TAVILY_API_KEY"),
        fallback_models=_split(fallbacks),
        extra_keys=tuple(keys[1:]),
        extra_providers=_extra_providers(base_url),
    )
    if not base.api_key and base.extra_providers:  # only a fallback provider configured: promote it
        url, pkeys, models = base.extra_providers[0]
        base = replace(base, api_key=pkeys[0], extra_keys=pkeys[1:], base_url=url, model=models[0], fallback_models=models[1:],
                       extra_providers=base.extra_providers[1:])
    if override and override.get("api_key"):
        url = override.get("base_url") or base.base_url
        return Settings(
            api_key=override["api_key"],
            base_url=url,
            model=override.get("model") or base.model,
            tavily_api_key=override.get("tavily_api_key") or base.tavily_api_key,
            byok=True,
            fallback_models=base.fallback_models if url == base.base_url else (),
        )
    if override and override.get("tavily_api_key"):
        return replace(base, tavily_api_key=override["tavily_api_key"])
    return base
