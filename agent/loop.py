"""The agent loop: model picks tools, we run them, stream trace events, repeat until a terminal tool.

Provider-agnostic: any OpenAI-compatible chat-completions endpoint (Groq, OpenRouter, ...).
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from typing import Callable

import openai

from .config import Settings
from .prompt import SYSTEM_PROMPT
from .tools import REGISTRY, TERMINAL_TOOLS, ToolContext, ToolError, tool_schemas

MAX_TURNS = 10
Event = dict
Emit = Callable[[Event], None]


def new_conversation(ctx: ToolContext) -> list[dict]:
    return [
        {
            "role": "system",
            "content": SYSTEM_PROMPT.format(today=date.today().strftime("%A %d %b %Y"), saturday=ctx.saturday.strftime("%A %d %b %Y")),
        }
    ]


def _client(settings: Settings) -> openai.OpenAI:
    return openai.OpenAI(api_key=settings.api_key, base_url=settings.base_url, max_retries=3, timeout=60)


def _call_model(client: openai.OpenAI, settings: Settings, messages: list[dict], tools: list[dict]):
    return client.chat.completions.create(
        model=settings.model,
        messages=messages,
        tools=tools,
        tool_choice="auto",
        temperature=0.4,
        max_tokens=4096,
    )


def _run_tool(ctx: ToolContext, name: str, raw_args: str) -> tuple[dict, str, bool]:
    """-> (payload for model, one-line summary, is_error)"""
    fn = REGISTRY.get(name)
    if fn is None:
        return {"error": f"Unknown tool {name}"}, f"unknown tool {name}", True
    try:
        args = json.loads(raw_args or "{}")
        if not isinstance(args, dict):
            raise ValueError("arguments must be a JSON object")
    except (json.JSONDecodeError, ValueError) as e:
        return {"error": f"Invalid JSON arguments: {e}"}, "invalid arguments", True
    try:
        out = fn(ctx, args)
        return out["result"], out["summary"], False
    except ToolError as e:
        return {"error": str(e)}, f"⚠️ {e}", True
    except Exception as e:  # tool bug or network failure: tell the model, keep going
        return {"error": f"{type(e).__name__}: {e}"}, f"⚠️ {type(e).__name__}: {e}", True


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
        return {"type": "error", "message": "No LLM API key configured. Set LLM_API_KEY (or GROQ_API_KEY) in Streamlit secrets."}
    client = _client(settings)
    ctx.tavily_key = settings.tavily_api_key
    ctx.rejected_submissions = 0
    tools = tool_schemas(ctx)
    nudged = False
    malformed_retries = 0

    for turn in range(1, MAX_TURNS + 1):
        emit({"type": "status", "text": f"Thinking (step {turn})…"})
        t0 = time.time()
        try:
            resp = _call_model(client, settings, messages, tools)
        except openai.RateLimitError:
            return {"type": "error", "message": "The free LLM tier is rate-limited right now. Wait ~30 seconds and try again."}
        except openai.AuthenticationError:
            return {"type": "error", "message": "The LLM API key was rejected. Check LLM_API_KEY in secrets."}
        except openai.NotFoundError:
            return {"type": "error", "message": f"Model '{settings.model}' not found at {settings.provider_name}. Set LLM_MODEL to a current tool-calling model."}
        except openai.BadRequestError as e:
            # Groq returns 400 tool_use_failed when the model emits a malformed tool call: retry once.
            if "tool_use_failed" in str(e) and malformed_retries < 2:
                malformed_retries += 1
                emit({"type": "warn", "text": "Model produced a malformed tool call; retrying."})
                continue
            return {"type": "error", "message": f"The model request failed: {e.message if hasattr(e, 'message') else e}"}
        except (openai.APIConnectionError, openai.APITimeoutError):
            return {"type": "error", "message": f"Couldn't reach {settings.provider_name}. Check your connection and try again."}
        except openai.APIStatusError as e:
            return {"type": "error", "message": f"{settings.provider_name} error {e.status_code}. Try again in a moment."}

        msg = resp.choices[0].message
        calls = msg.tool_calls or []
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
            if nudged:
                return {"type": "error", "message": "The agent stopped without producing a plan. Please try again or rephrase."}
            nudged = True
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
            return outcome

    return {"type": "error", "message": f"The agent hit its {MAX_TURNS}-step limit without finishing. Try simpler constraints."}
