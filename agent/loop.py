"""The agent loop: model picks tools, we run them, stream trace events, repeat until a terminal tool.

Provider-agnostic: any OpenAI-compatible chat-completions endpoint (Groq, OpenRouter, ...).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from types import SimpleNamespace as NS
from typing import Callable

import openai

from .config import Settings
from .prompt import SYSTEM_PROMPT
from .tools import REGISTRY, TERMINAL_TOOLS, PlanRejected, ToolContext, ToolError, external_tools_prompt, tool_schemas

MAX_TURNS = 12
MAX_RATE_WAIT = 60  # Groq free-tier per-minute limits reset within a minute
DRAFT_TOOLS = {"estimate_cost", "validate_plan", "submit_final_plan"}
MALFORMED = ("tool_use_failed", "tool call validation failed", "failed to parse tool call", "not in request.tools", "failed_generation")

# (api_key, base_url, model) -> unix time until which it's rate-limited. Process-wide so the next run (or another
# visitor) starts on a route that isn't cooling down.
_cooldown: dict[tuple[str, str, str], float] = {}
_sleep = time.sleep  # indirection so tests can skip real waits
Event = dict
Emit = Callable[[Event], None]


def new_conversation(ctx: ToolContext) -> list[dict]:
    saturday = ctx.saturday.strftime("%A %d %b %Y")
    content = SYSTEM_PROMPT.format(today=date.today().strftime("%A %d %b %Y"), saturday=saturday)
    return [{"role": "system", "content": content + external_tools_prompt(saturday)}]


def _client(settings: Settings) -> openai.OpenAI:
    # no SDK retries: on a free tier it's much faster to fail over to another key/model than to wait out a 429
    return openai.OpenAI(api_key=settings.api_key, base_url=settings.base_url, max_retries=0, timeout=60)


def _approx_tokens(messages: list[dict], tools: list[dict]) -> int:
    return int(len(json.dumps(messages, ensure_ascii=False)) / 3.3 + len(json.dumps(tools)) / 3.3)


def _max_tokens(settings: Settings, messages: list[dict], tools: list[dict]) -> int:
    # Groq counts prompt + max_tokens against an 8K tokens-per-minute free limit and rejects (413) anything larger,
    # so ask only for what fits.
    if "groq" in settings.base_url:
        return max(1500, min(4096, 7600 - _approx_tokens(messages, tools)))
    return 4096


def _extra_body(settings: Settings) -> dict | None:
    # DeepSeek thinks by default, and in thinking mode with tools it 400s unless every earlier turn's reasoning_content
    # is sent back. A planner doesn't need it: non-thinking mode is faster, cheaper and honours temperature.
    if "deepseek" in settings.base_url:
        return {"thinking": {"type": "disabled"}}
    return None


def _call_model(client: openai.OpenAI, settings: Settings, messages: list[dict], tools: list[dict]):
    return client.chat.completions.create(
        model=settings.model,
        messages=messages,
        tools=tools,
        tool_choice="auto",
        temperature=0.4,
        max_tokens=_max_tokens(settings, messages, tools),
        extra_body=_extra_body(settings),
    )


def _retry_after(e: Exception) -> float:
    try:
        h = e.response.headers  # type: ignore[attr-defined]
        if h.get("retry-after"):
            return min(float(h["retry-after"]), 120)
        reset = h.get("x-ratelimit-reset-tokens") or ""
        if reset.endswith("ms"):
            return float(reset[:-2]) / 1000
        if reset.endswith("s") and "m" not in reset:
            return float(reset[:-1])
    except Exception:
        pass
    return 20.0


def _shrink_old_drafts(messages: list[dict]):
    """Earlier drafts (estimate/validate/submit arguments) are superseded by the newest one: stub them out so the
    conversation stays under free-tier token limits."""
    seen_latest = False
    for m in reversed(messages):
        for tc in m.get("tool_calls") or []:
            if tc["function"]["name"] in DRAFT_TOOLS:
                if seen_latest and tc["function"]["arguments"] != '{"_omitted":"earlier draft"}':
                    tc["function"]["arguments"] = '{"_omitted":"earlier draft"}'
                seen_latest = True


def _norm_name(name: str | None) -> str:
    """Open models sometimes decorate tool names: 'functions.get_weather', 'get_weather<|channel|>commentary', '"get_weather"'."""
    n = (name or "").strip().strip("\"'` ")
    n = n.split("<|")[0].split("(")[0].strip()
    if n.startswith("functions."):
        n = n[len("functions."):]
    if n not in REGISTRY:
        n = n.rsplit(".", 1)[-1]
    return n


def _parse_args(raw) -> dict:
    """Lenient JSON-object parsing for tool arguments. Raises ValueError if nothing usable is found."""
    if isinstance(raw, dict):
        return raw
    text = (raw or "").strip() or "{}"
    attempts = [text]
    fenced = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)  # ```json ... ```
    attempts.append(fenced)
    attempts.append(re.sub(r",\s*([}\]])", r"\1", fenced))  # trailing commas
    for t in attempts:
        try:
            val = json.loads(t)
        except json.JSONDecodeError:
            start = t.find("{")
            if start < 0:
                continue
            try:
                val, _ = json.JSONDecoder().raw_decode(t[start:])
            except json.JSONDecodeError:
                continue
        if isinstance(val, str):  # double-encoded: "{\"city\": ...}"
            try:
                val = json.loads(val)
            except json.JSONDecodeError:
                continue
        if isinstance(val, dict):
            return val
    raise ValueError("arguments must be a JSON object")


def _salvage_calls(e: Exception) -> list:
    """Groq rejects a malformed tool call with 400 tool_use_failed but returns what the model wrote in
    `failed_generation`. Recover the intended calls from it so the run continues without another LLM call.
    Handles '<function=name>{...}</function>', '<function=name{...}>' and JSON {"name": ..., "arguments": ...}."""
    body = getattr(e, "body", None)
    gen = ""
    if isinstance(body, dict):
        gen = body.get("failed_generation") or (body.get("error") or {}).get("failed_generation") or ""
    if not isinstance(gen, str) or not gen.strip():
        return []
    dec = json.JSONDecoder()
    found: list[tuple[str, dict]] = []
    for m in re.finditer(r"<function[=\s]+([\w.\-]+)", gen):
        brace = gen.find("{", m.end())
        if brace < 0 or brace - m.end() > 5:
            continue
        try:
            args, _ = dec.raw_decode(gen[brace:])
        except json.JSONDecodeError:
            continue
        found.append((m.group(1), args))
    if not found:
        i = 0
        while (i := min([x for x in (gen.find("{", i), gen.find("[", i)) if x >= 0], default=-1)) >= 0:
            try:
                val, end = dec.raw_decode(gen[i:])
            except json.JSONDecodeError:
                i += 1
                continue
            for obj in (val if isinstance(val, list) else val.get("tool_calls", [val]) if isinstance(val, dict) else []):
                if isinstance(obj, dict):
                    fn = obj.get("function") if isinstance(obj.get("function"), dict) else obj
                    args = fn.get("arguments", fn.get("parameters", {}))
                    try:
                        found.append((fn.get("name", ""), _parse_args(args)))
                    except ValueError:
                        pass
            i += end
    calls = []
    for k, (name, args) in enumerate(found):
        name = _norm_name(name)
        if name in REGISTRY and isinstance(args, dict):
            calls.append(NS(id=f"repaired_{int(time.time() * 1000)}_{k}", function=NS(name=name, arguments=json.dumps(args, ensure_ascii=False))))
    return calls


def _normalize_calls(calls, turn: int) -> list:
    """Clean tool names and make sure every call has an id the tool result can point back to."""
    return [
        NS(id=getattr(c, "id", None) or f"call_{turn}_{k}", function=NS(name=_norm_name(c.function.name), arguments=c.function.arguments or "{}"))
        for k, c in enumerate(calls)
    ]


def _run_tool(ctx: ToolContext, name: str, raw_args: str) -> tuple[dict, str, bool | str]:
    """-> (payload for model, one-line summary, status): status is False (ok), True (error) or "rejected"
    (the draft failed validation and goes back to the model: an expected step, not a failure)."""
    fn = REGISTRY.get(name)
    if fn is None:
        return {"error": f"Unknown tool '{name}'. Available tools: {', '.join(REGISTRY)}"}, f"unknown tool {name}", True
    try:
        args = _parse_args(raw_args)
        args = {k: v for k, v in args.items() if v is not None}
    except ValueError as e:
        return {"error": f"Invalid JSON arguments ({e}). Send the arguments as one JSON object."}, "invalid arguments, asked the model to resend", True
    try:
        out = fn(ctx, args)
        return out["result"], out["summary"], False
    except PlanRejected as e:
        return {"error": str(e)}, str(e).replace("Plan rejected by validation", "Checker sent the draft back", 1), "rejected"
    except ToolError as e:
        return {"error": str(e)}, str(e), True
    except Exception as e:  # tool bug or network failure: tell the model, keep going
        return {"error": f"{type(e).__name__}: {e}"}, f"{type(e).__name__}: {e}", True


def _short_args(raw: str) -> str:
    try:
        args = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return raw[:80]
    if "items" in args and isinstance(args["items"], list):
        return f"{len(args['items'])} items"
    parts = []
    for k, v in args.items():
        if isinstance(v, list):
            v = ", ".join(map(str, v))
        parts.append(f"{k}={v}")
    s = "; ".join(parts)
    return s if len(s) < 140 else s[:137] + "…"


def run_agent(settings: Settings, ctx: ToolContext, messages: list[dict], emit: Emit) -> dict:
    """Run until the model submits a plan or asks a question. Mutates `messages`.

    Returns {"type": "plan" | "clarify" | "error", ...}.
    """
    if not settings.api_key:
        return {"type": "error", "message": "No LLM API key configured. Set DEEPSEEK_API_KEY (or LLM_API_KEY / GROQ_API_KEY) in the host's environment, secrets or .env."}
    ctx.tavily_key = settings.tavily_api_key
    ctx.rejected_submissions = 0
    ctx.validations = 0
    tools = tool_schemas(ctx)
    nudges = 0
    malformed_retries = 0
    hint: dict | None = None  # one-off correction sent with the next request only (never stored in the conversation)
    routes = settings.routes
    ri = 0
    dead: set = set()  # (kind, value) pairs ruled out this run: ("key", k), ("model", (url, m)), ("url", url)
    clients: dict = {}
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "llm_calls": 0}

    def done(out: dict) -> dict:
        out["usage"] = usage
        r = routes[min(ri, len(routes) - 1)]
        out["model"], out["route"] = r.model, r.label
        return out

    def usable(r) -> bool:
        return ("key", r.api_key) not in dead and ("model", (r.base_url, r.model)) not in dead and ("url", r.base_url) not in dead

    waited, switches = [0.0], [0]

    def cooling(r) -> float:
        return max(0.0, _cooldown.get((r.api_key, r.base_url, r.model), 0) - time.time())

    def advance(reason: str) -> bool:
        """Move to the next usable route (wrapping round, preferring routes not rate-limited); emit a trace warning.
        If every usable route is cooling down, wait for the soonest one when that's short. False if none left."""
        nonlocal ri
        switches[0] += 1
        if switches[0] > 3 * len(routes) + 3:
            return False
        cur = routes[ri]
        order = [(ri + k) % len(routes) for k in range(1, len(routes) + 1)]
        cands = [j for j in order if usable(routes[j])]
        if not cands:
            return False
        ready = [j for j in cands if cooling(routes[j]) == 0]
        if ready:
            nxt = ready[0]
        else:
            nxt = min(cands, key=lambda j: cooling(routes[j]))
            wait = cooling(routes[nxt])
            if waited[0] + wait > MAX_RATE_WAIT:
                return False
            waited[0] += wait
            emit({"type": "recovered", "text": f"All free-tier limits hit; waiting {wait:.0f}s for {routes[nxt].label}."})
            _sleep(wait + 0.5)
        if nxt != ri:
            emit({"type": "recovered", "text": f"{cur.label} is {reason}; switching to {routes[nxt].label}."})
        ri = nxt
        return True

    # start on the first route that isn't cooling down from an earlier run
    ri = next((j for j, r in enumerate(routes) if cooling(r) == 0), 0)

    turn = 0
    last_error = ""
    while turn < MAX_TURNS:
        turn += 1
        emit({"type": "status", "text": f"Thinking (step {turn})…"})
        t0 = time.time()
        r = routes[ri]
        _shrink_old_drafts(messages)
        client = clients.get((r.api_key, r.base_url)) or clients.setdefault((r.api_key, r.base_url), _client(replace(settings, api_key=r.api_key, base_url=r.base_url)))
        resp = None
        try:
            resp = _call_model(client, replace(settings, api_key=r.api_key, base_url=r.base_url, model=r.model), messages + ([hint] if hint else []), tools)
            hint = None
        except (openai.RateLimitError, openai.NotFoundError, openai.BadRequestError) as e:
            text = str(e)
            # Groq returns 400 when the model emits a malformed tool call. 1) repair it from failed_generation,
            # 2) retry with a short correction, 3) move to another model.
            if any(m in text.lower() for m in MALFORMED):
                repaired = _salvage_calls(e)
                if repaired:
                    hint = None
                    emit({"type": "recovered", "text": f"Model's tool call was badly formatted; repaired it ({', '.join(c.function.name for c in repaired)}) and carried on."})
                    resp = NS(choices=[NS(message=NS(content="", tool_calls=repaired))], usage=None)
                elif malformed_retries < 2:
                    malformed_retries += 1
                    hint = {"role": "user", "content": "Your last tool call was rejected as malformed. Call the tools again using the standard "
                            "function-calling format: an exact tool name from the list and the arguments as one valid JSON object."}
                    emit({"type": "recovered", "text": f"Model's tool call was badly formatted; asking it to resend (retry {malformed_retries}/2)."})
                    turn -= 1
                    continue
                else:
                    malformed_retries = 0
                    hint = None
                    dead.add(("model", (r.base_url, r.model)))
                    if advance("struggling with tool calls"):
                        turn -= 1
                        continue
                    return done({"type": "error", "message": "Every available model kept sending malformed tool calls. Please press Try again."})
            else:
                rate_limited = isinstance(e, openai.RateLimitError)
                if rate_limited:
                    _cooldown[(r.api_key, r.base_url, r.model)] = time.time() + _retry_after(e)
                missing = isinstance(e, openai.NotFoundError) or any(x in text for x in ("decommissioned", "model_not_found", "does not support tool", "No endpoints found"))
                if rate_limited or missing:
                    if missing:
                        dead.add(("model", (r.base_url, r.model)))
                    last_error = "rate-limited" if rate_limited else "unavailable"
                    if advance(last_error):
                        turn -= 1
                        continue
                    if rate_limited:
                        return done({"type": "error", "message": "Every configured LLM key/model is rate-limited right now. Wait ~30 seconds and try again, or add your own key in the sidebar."})
                    return done({"type": "error", "message": f"Model '{r.model}' isn't available at {r.provider}. Set LLM_MODEL to a current tool-calling model."})
                return done({"type": "error", "message": f"The model request failed: {getattr(e, 'message', text)}"})
        except openai.AuthenticationError:
            dead.add(("key", r.api_key))
            if advance("using a key that was rejected"):
                turn -= 1
                continue
            return done({"type": "error", "message": "The LLM API key was rejected. Check LLM_API_KEY in secrets/.env (or the key in the sidebar)."})
        except (openai.APIConnectionError, openai.APITimeoutError, openai.InternalServerError, openai.APIStatusError) as e:
            # provider down -> skip all its routes; other statuses (e.g. Groq's 413 "request too large" for a
            # small per-minute token budget) -> just try the next route
            status = getattr(e, "status_code", None)
            if status == 413:  # request bigger than this route's tokens-per-minute
                _cooldown[(r.api_key, r.base_url, r.model)] = time.time() + 60
                dead.add(("model", (r.base_url, r.model)))
            elif status == 402:  # paid provider (e.g. DeepSeek) out of credit: this key is done for the run
                dead.add(("key", r.api_key))
                if advance("out of credit"):
                    turn -= 1
                    continue
                return done({"type": "error", "message": f"The {r.provider} account is out of credit and no other LLM route is available. Top it up or add another key."})
            elif not isinstance(e, openai.APIStatusError) or isinstance(e, openai.InternalServerError):
                dead.add(("url", r.base_url))
            if advance("not responding" if ("url", r.base_url) in dead else f"returning error {getattr(e, 'status_code', '')}"):
                turn -= 1
                continue
            if isinstance(e, (openai.APIConnectionError, openai.APITimeoutError)):
                return done({"type": "error", "message": f"Couldn't reach {r.provider}. Check your connection and try again."})
            return done({"type": "error", "message": f"{r.provider} error {getattr(e, 'status_code', '')}. Try again in a moment."})

        u = getattr(resp, "usage", None)
        usage["llm_calls"] += 1
        usage["prompt_tokens"] += getattr(u, "prompt_tokens", 0) or 0
        usage["completion_tokens"] += getattr(u, "completion_tokens", 0) or 0

        msg = resp.choices[0].message
        calls = _normalize_calls(msg.tool_calls or [], turn)
        if msg.content and msg.content.strip():
            emit({"type": "thought", "text": msg.content.strip()})
        emit({"type": "llm", "text": f"model chose {len(calls)} tool call(s)", "ms": int((time.time() - t0) * 1000)})

        assistant = {"role": "assistant", "content": msg.content or ""}
        if calls:
            assistant["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"}}
                for c in calls
            ]
        messages.append(assistant)

        if not calls:
            # The model answered in prose instead of calling a tool. Nudge it; if it does that again, hand the
            # conversation to another model before giving up.
            nudges += 1
            if nudges >= 2:
                dead.add(("model", (r.base_url, r.model)))
                if nudges > 3 or not advance("not calling tools"):
                    return done({"type": "error", "message": "The agent stopped without producing a plan. Please try again or rephrase."})
            emit({"type": "recovered", "text": "Model replied without calling a tool; nudging it to continue."})
            messages.append({"role": "user", "content": "Please continue using the tools and finish with submit_final_plan or ask_clarifying_question."})
            continue

        # run non-terminal tools concurrently; terminal ones after, in order
        normal = [c for c in calls if c.function.name not in TERMINAL_TOOLS]
        terminal = [c for c in calls if c.function.name in TERMINAL_TOOLS]
        results: dict[str, tuple[dict, str, bool, int]] = {}

        # Tools run in worker threads; all emit() calls stay on this thread (UI frameworks need that).
        def exec_tool(c):
            t = time.time()
            payload, summary, err = _run_tool(ctx, c.function.name, c.function.arguments)
            return payload, summary, err, int((time.time() - t) * 1000)

        def start(c):
            emit({"type": "tool_start", "name": c.function.name, "args": _short_args(c.function.arguments)})

        def finish(c, r):
            results[c.id] = r
            emit({"type": "tool_end", "name": c.function.name, "summary": r[1], "error": r[2], "ms": r[3]})

        def run(c):
            start(c)
            r = exec_tool(c)
            finish(c, r)
            return c.id, r

        # parse_preferences must finish before tools that depend on it
        first = [c for c in normal if c.function.name == "parse_preferences"]
        rest = [c for c in normal if c.function.name != "parse_preferences"]
        for c in first:
            run(c)
        if rest:
            for c in rest:
                start(c)
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = {pool.submit(exec_tool, c): c for c in rest}
                for fut in as_completed(futures):
                    finish(futures[fut], fut.result())

        outcome = None
        for c in terminal:
            if outcome is not None:
                results[c.id] = ({"error": "Ignored: run already finished."}, "ignored", True, 0)
                continue
            cid, r = run(c)
            results[cid] = r
            payload, _, err, _ = r
            if not err:
                if c.function.name == "submit_final_plan":
                    outcome = {"type": "plan", "plan": payload}
                else:
                    outcome = {"type": "clarify", **payload}

        for c in calls:
            payload, _, _, _ = results[c.id]
            if c.function.name == "ask_clarifying_question" and outcome and outcome["type"] == "clarify":
                payload = {"status": "Question shown to the user. Their answer follows."}
            elif c.function.name == "submit_final_plan" and outcome and outcome["type"] == "plan":
                # keep the conversation small for follow-up refinements
                payload = {
                    "status": "Plan shown to the user.",
                    "items": [{"place_id": (i.get("place") or {}).get("id"), "title": i["title"], "start": i["start"], "end": i["end"]} for i in payload["items"]],
                    "totals": payload["totals"],
                }
            messages.append({"role": "tool", "tool_call_id": c.id, "content": json.dumps(payload, ensure_ascii=False)})

        if outcome:
            return done(outcome)

    return done({"type": "error", "message": f"The agent hit its {MAX_TURNS}-step limit without finishing. Try simpler constraints."})
