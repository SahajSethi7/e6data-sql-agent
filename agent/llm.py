"""Thin LLM layer: a provider-neutral chat session the agent loop talks to.

Why a session object instead of passing message lists around: Gemini returns
opaque parts (e.g. thought signatures) that must be sent back unchanged on the
next turn. The session keeps the provider's raw history, and the loop only ever
sees neutral LLMTurn/ToolCall objects. A scripted fake implements the same
interface so the loop is testable offline.
"""
from __future__ import annotations

import random
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol


@dataclass
class ToolCall:
    id: str | None
    name: str
    args: dict


@dataclass
class LLMTurn:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    usage: dict = field(default_factory=dict)  # {"input", "output", "thinking"}
    latency_ms: int = 0
    finish_reason: str | None = None


class ChatSession(Protocol):
    def add_user(self, text: str) -> None: ...
    def generate(self, use_tools: bool) -> LLMTurn: ...
    def add_tool_results(self, results: list[tuple[ToolCall, dict]]) -> None: ...


RetryHook = Callable[[int, float, str], None]


class RateLimiter:
    """Process-wide spacing of request starts: at most `rpm` per minute across all threads.

    Free-tier limits are per project, so parallel eval workers must share one limiter.
    """

    def __init__(self, rpm: int):
        self.interval = 60.0 / max(rpm, 1)
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self.interval
        if start > now:
            time.sleep(start - now)


_LIMITERS: dict[int, RateLimiter] = {}
_LIMITERS_LOCK = threading.Lock()


def shared_limiter(rpm: int) -> RateLimiter:
    with _LIMITERS_LOCK:
        return _LIMITERS.setdefault(rpm, RateLimiter(rpm))


# ---------------------------------------------------------------- Gemini
def _to_schema(spec: dict):
    from google.genai import types

    kind = spec.get("type", "string").upper()
    if kind == "OBJECT":
        props = {k: _to_schema(v) for k, v in spec.get("properties", {}).items()}
        return types.Schema(type="OBJECT", properties=props, required=spec.get("required", []))
    return types.Schema(type=kind, description=spec.get("description"))


class GeminiLLM:
    RETRYABLE = {429, 500, 502, 503, 504}

    def __init__(self, model: str, api_key: str, rpm: int, max_retries: int,
                 temperature: float | None = None, thinking_level: str | None = None):
        from google import genai
        from google.genai import types

        self.model_name = model
        self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=120_000))
        self._limiter = shared_limiter(rpm)
        self._max_retries = max_retries
        self._temperature = temperature
        self._thinking_level = thinking_level

    def session(self, system: str, tools: list[dict], on_retry: RetryHook | None = None) -> "GeminiSession":
        return GeminiSession(self, system, tools, on_retry)


class GeminiSession:
    def __init__(self, llm: GeminiLLM, system: str, tools: list[dict], on_retry: RetryHook | None):
        from google.genai import types

        self.t = types
        self.llm = llm
        self.contents: list = []
        self.on_retry = on_retry
        decls = []
        for spec in tools:
            params = spec.get("parameters", {})
            kw = {"name": spec["name"], "description": spec["description"]}
            if params.get("properties"):
                kw["parameters"] = _to_schema(params)
            decls.append(types.FunctionDeclaration(**kw))
        base = dict(system_instruction=system,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
        if llm._temperature is not None:  # only override when explicitly configured
            base["temperature"] = llm._temperature
        if llm._thinking_level:
            base["thinking_config"] = types.ThinkingConfig(thinking_level=llm._thinking_level)
        self.cfg_plain = types.GenerateContentConfig(**base)
        # mode=ANY: the model must answer through a tool call, so every run ends in
        # final_answer (with its SQL) instead of free text we can't verify.
        self.cfg_tools = types.GenerateContentConfig(
            **base,
            tools=[types.Tool(function_declarations=decls)],
            tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="ANY")),
        )

    def add_user(self, text: str) -> None:
        self.contents.append(self.t.Content(role="user", parts=[self.t.Part(text=text)]))

    def add_tool_results(self, results: list[tuple[ToolCall, dict]]) -> None:
        parts = [self.t.Part(function_response=self.t.FunctionResponse(id=c.id, name=c.name, response=r))
                 for c, r in results]
        self.contents.append(self.t.Content(role="user", parts=parts))

    def _call(self, cfg):
        from google.genai import errors

        attempt = 0
        while True:
            self.llm._limiter.wait()
            try:
                return self.llm._client.models.generate_content(
                    model=self.llm.model_name, contents=self.contents, config=cfg)
            except errors.APIError as e:
                attempt += 1
                if e.code not in self.llm.RETRYABLE or attempt > self.llm._max_retries:
                    raise
                m = re.search(r"retry(?:Delay)?['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", str(e))
                wait = float(m.group(1)) if m else min(60.0, 2.0 ** attempt + random.random())
                if self.on_retry:
                    self.on_retry(attempt, wait, f"{e.code}: {str(e)[:200]}")
                time.sleep(wait)

    def generate(self, use_tools: bool) -> LLMTurn:
        t0 = time.perf_counter()
        resp = self._call(self.cfg_tools if use_tools else self.cfg_plain)
        latency = int((time.perf_counter() - t0) * 1000)
        um = resp.usage_metadata
        usage = {
            "input": (um.prompt_token_count or 0) if um else 0,
            "output": (um.candidates_token_count or 0) if um else 0,
            "thinking": (getattr(um, "thoughts_token_count", 0) or 0) if um else 0,
        }
        cand = resp.candidates[0] if resp.candidates else None
        finish = str(cand.finish_reason.name if cand and cand.finish_reason else None)
        text, calls = [], []
        if cand and cand.content:
            self.contents.append(cand.content)  # raw, unmodified (keeps thought signatures)
            for p in cand.content.parts or []:
                if p.function_call:
                    calls.append(ToolCall(id=p.function_call.id, name=p.function_call.name,
                                          args=dict(p.function_call.args or {})))
                elif p.text and not getattr(p, "thought", False):
                    text.append(p.text)
        return LLMTurn(text="".join(text).strip(), calls=calls, usage=usage,
                       latency_ms=latency, finish_reason=finish)


# ---------------------------------------------------------------- Fake (tests / offline demo)
class ScriptedLLM:
    """Replays a fixed list of turns. Records what the agent sent back, for assertions."""

    model_name = "scripted-fake"

    def __init__(self, turns: list[LLMTurn]):
        self.turns = list(turns)
        self.received: list[list[tuple[ToolCall, dict]]] = []
        self.user_messages: list[str] = []

    def session(self, system: str, tools: list[dict], on_retry: RetryHook | None = None) -> "ScriptedLLM":
        return self

    def add_user(self, text: str) -> None:
        self.user_messages.append(text)

    def add_tool_results(self, results: list[tuple[ToolCall, dict]]) -> None:
        self.received.append(results)

    def generate(self, use_tools: bool) -> LLMTurn:
        if not self.turns:
            raise RuntimeError("ScriptedLLM ran out of turns")
        turn = self.turns.pop(0)
        turn.usage = turn.usage or {"input": 100, "output": 20, "thinking": 0}
        return turn
