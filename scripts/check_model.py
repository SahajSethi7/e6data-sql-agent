"""Check which Gemini models your key can use, and which are answering right now.

    uv run python scripts/check_model.py                          # GEMINI_MODEL + fallbacks
    uv run python scripts/check_model.py gemini-3.7-flash gemini-3.6-flash

For each model: one tiny function-calling request, retried on 429/503 with backoff
(5s, 10s, 20s). Prints latency and token usage, so you also see thinking-token cost.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.config import Config, api_key  # noqa: E402

FALLBACKS = ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]


def probe(model: str, cfg: Config, key: str, attempts: int = 4) -> str:
    from google.genai import errors

    from agent.llm import GeminiLLM
    from agent.tools import TOOL_SPECS

    llm = GeminiLLM(model, key, rpm=60, max_retries=0,
                    temperature=cfg.temperature, thinking_level=cfg.thinking_level)
    for i in range(attempts):
        s = llm.session("You are a connectivity test. Call list_tables.", TOOL_SPECS)
        s.add_user("List the tables.")
        try:
            turn = s.generate(use_tools=True)
            calls = [c.name for c in turn.calls]
            ok = "OK  " if calls == ["list_tables"] else "ODD "
            return f"{ok} {turn.latency_ms:>6} ms  calls={calls}  tokens={turn.usage}"
        except errors.APIError as e:
            if e.code in (429, 503) and i < attempts - 1:
                wait = 5 * 2 ** i
                print(f"    {model}: {e.code}, retrying in {wait}s ...", flush=True)
                time.sleep(wait)
                continue
            return f"FAIL ({e.code}) {str(e)[:120]}"
    return "FAIL"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from google import genai

    cfg = Config()
    key = api_key()
    wanted = sys.argv[1:] or list(dict.fromkeys([cfg.model] + FALLBACKS))

    # Keep a reference: in google-genai 3.x a Client closes its HTTP connection when it is
    # garbage-collected, and models.list() pages lazily, so an inline Client(...) dies mid-loop.
    client = genai.Client(api_key=key)
    available = set()
    for m in client.models.list():
        if "generateContent" in (getattr(m, "supported_actions", None) or []):
            available.add(m.name.removeprefix("models/"))
    print("Flash models your key can call:", ", ".join(sorted(n for n in available if "flash" in n)))
    print(f"\nProbing (GEMINI_MODEL in .env is {cfg.model}):")

    results = {}
    for model in wanted:
        if model not in available:
            results[model] = "not available to this key"
        else:
            print(f"  {model} ...", flush=True)
            results[model] = probe(model, cfg, key)

    print("\nResults:")
    for model, r in results.items():
        print(f"  {model:<24} {r}")
    working = [m for m, r in results.items() if r.startswith("OK")]
    if working:
        # Recommend the fastest responder: an agent run makes ~6 sequential calls.
        latency = {m: int(results[m].split()[1]) for m in working}
        best = min(working, key=latency.get)
        if best != cfg.model:
            print(f"\nFastest working model: {best} ({latency[best]} ms). "
                  f"Set GEMINI_MODEL={best} in .env if you want to switch.")
        else:
            print(f"\n{best} works and is the fastest. Nothing to change.")
    else:
        print("\nNothing answered. 503s are server-side load; try again in a few minutes.")


if __name__ == "__main__":
    main()
