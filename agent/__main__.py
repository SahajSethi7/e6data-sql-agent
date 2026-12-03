"""CLI: python -m agent "your question" """
from __future__ import annotations

import argparse
import sys

from .config import Config, api_key
from .llm import GeminiLLM
from .loop import run_agent


def main() -> None:
    # Windows consoles default to cp1252; model text can contain any Unicode.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="python -m agent", description="Ask a question about the TPC-H data.")
    ap.add_argument("question", nargs="+")
    ap.add_argument("--model", help="override GEMINI_MODEL")
    args = ap.parse_args()
    question = " ".join(args.question)

    cfg = Config()
    llm = GeminiLLM(args.model or cfg.model, api_key(), cfg.llm_rpm, cfg.llm_max_retries, cfg.temperature, cfg.thinking_level)
    r = run_agent(question, llm, cfg)

    t = r.totals
    print(f"\nQuestion : {r.question}")
    print(f"Status   : {r.status}")
    print(f"Answer   : {r.answer or '-'}")
    if r.sql:
        print(f"SQL      :\n{r.sql}")
    if r.result.get("ok"):
        cols = r.result["columns"]
        print("Result   : " + " | ".join(cols))
        for row in r.result["rows"][:10]:
            print("           " + " | ".join(str(v) for v in row))
        if r.result["row_count"] > 10:
            print(f"           ... {r.result['row_count']} rows total")
    if r.ungrounded_numbers:
        print(f"Warning  : numbers in the answer not found in the result: {r.ungrounded_numbers}")
    print(f"Cost     : {r.duration_ms/1000:.1f}s, {t['llm_calls']} LLM calls, "
          f"{t['input_tokens']:,} in / {t['output_tokens']:,} out / {t['thinking_tokens']:,} thinking tokens, "
          f"{t['tool_calls']} tool calls")
    print(f"Log      : {r.log_path}")
    print(f"Readable : python scripts/render_log.py \"{r.log_path}\"")
    sys.exit(0 if r.status in ("answered", "declined") else 1)


if __name__ == "__main__":
    main()
