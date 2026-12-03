"""Render a run log (JSONL) as a Markdown timeline a stranger can follow.

    python scripts/render_log.py logs/runs/<file>.jsonl            # print
    python scripts/render_log.py logs/runs/<file>.jsonl --write    # write <file>.md next to it
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.logger import read_log  # noqa: E402


def _table(res: dict, max_rows: int = 10) -> str:
    cols, rows = res.get("columns", []), res.get("rows", [])
    if not cols:
        return ""
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(str(v) for v in r) + " |" for r in rows[:max_rows]]
    more = res.get("row_count", len(rows)) - min(len(rows), max_rows)
    if more > 0:
        out.append(f"\n_... {more} more rows ({res.get('row_count')} total)_")
    return "\n".join(out)


def _tool_result(res: dict) -> str:
    if not res.get("ok"):
        return f"**ERROR:** `{res.get('error')}`"
    if "columns" in res and "rows" in res:
        return _table(res)
    if "tables" in res:
        return _table({"columns": ["table", "rows", "columns"],
                       "rows": [[t["table"], f"{t['rows']:,}",
                                 ", ".join(c["name"] for c in t["columns"]) if isinstance(t["columns"], list) else t["columns"]]
                                for t in res["tables"]]}, 20)
    if isinstance(res.get("columns"), list):
        return f"`{res['table']}`: " + ", ".join(f"{c['name']} {c['type']}" for c in res["columns"])
    body = {k: v for k, v in res.items() if k != "ok"}
    return "`" + json.dumps(body, ensure_ascii=False)[:800] + "`"


def render(events: list[dict]) -> str:
    md: list[str] = []
    for e in events:
        t = f"`+{e.get('t_ms', 0) / 1000:6.2f}s`"  # tolerate older logs with partial envelopes
        ty = e["type"]
        if ty == "run_start":
            md += [f"# Run {e['run_id']}", "",
                   f"**Question:** {e['question']}", "",
                   f"**Model:** `{e['model']}` &nbsp; **Config:** `{e['config_fingerprint']}` &nbsp; **Started:** {e['ts']}", "",
                   "<details><summary>System prompt and config</summary>\n",
                   "```\n" + e["system_prompt"] + "\n```",
                   "```json\n" + json.dumps(e["config"], indent=1) + "\n```", "</details>", "", "## Timeline", ""]
        elif ty == "plan":
            md += [f"### {t} Plan", "", e["text"] or "_(empty plan)_", ""]
        elif ty == "llm_call":
            u = e["usage"]
            calls = ", ".join(c["name"] for c in e["calls"]) or "-"
            md += [f"{t} **LLM** step {e['step']} ({e['purpose']}): {e['latency_ms']} ms, "
                   f"{u.get('input', 0)} in / {u.get('output', 0)} out / {u.get('thinking', 0)} thinking tokens "
                   f"-> calls: {calls}" + (f" (finish: {e['finish_reason']})" if e.get("finish_reason") not in (None, "STOP", "None") else ""), ""]
            if e.get("text") and e["purpose"] != "plan":
                md += [f"> {e['text'][:600]}", ""]
        elif ty == "tool_call":
            args = e["args"]
            who = "" if e["caller"] == "model" else f" _(by {e['caller']})_"
            md += [f"#### {t} Tool `{e['name']}`{who}, step {e['step']}, {e['latency_ms']} ms", ""]
            if "sql" in args:
                md += ["```sql\n" + args["sql"].strip() + "\n```"]
            elif args:
                md += [f"Args: `{json.dumps(args)}`"]
            md += ["", _tool_result(e["result"]), ""]
        elif ty == "llm_retry":
            md += [f"{t} **LLM retry** #{e['attempt']} after {e['wait_s']}s: `{e['error'][:150]}`", ""]
        elif ty == "budget_exceeded":
            md += [f"{t} **Budget exceeded**: `{json.dumps({k: v for k, v in e.items() if k not in ('run_id', 'seq', 'ts', 't_ms', 'type')})}`", ""]
        elif ty == "calls_ignored_after_final":
            md += [f"{t} Ignored calls after final_answer: {e['names']}", ""]
        elif ty == "error":
            md += [f"### {t} ERROR", "", f"`{e['error']}`", "", "```\n" + e.get("traceback", "") + "\n```", ""]
        elif ty == "final":
            md += ["## Final output", "", f"**Status:** `{e['status']}`", "", f"**Answer:** {e['answer'] or '-'}", ""]
            if e["sql"]:
                md += ["```sql\n" + e["sql"] + "\n```", "", "Verified result (re-run by harness):", "", _tool_result(e["result"]), ""]
            if e.get("ungrounded_numbers"):
                md += [f"**Warning:** numbers in the answer not found in the result: {e['ungrounded_numbers']}", ""]
        elif ty == "eval":
            md += [f"## Eval verdict: {'PASS' if e['correct'] else 'FAIL'} ({e['id']})", "", f"`{e['reason']}`", ""]
        elif ty == "run_end":
            tt = e["totals"]
            md += ["## Cost", "",
                   "| status | wall time | LLM calls | input tok | output tok | thinking tok | tool calls | tool errors | LLM retries | LLM time | tool time |",
                   "|---|---|---|---|---|---|---|---|---|---|---|",
                   f"| {e['status']} | {e['duration_ms'] / 1000:.2f}s | {tt['llm_calls']} | {tt['input_tokens']:,} | {tt['output_tokens']:,} | "
                   f"{tt['thinking_tokens']:,} | {tt['tool_calls']} | {tt['tool_errors']} | {tt['llm_retries']} | "
                   f"{tt['llm_ms'] / 1000:.2f}s | {tt['tool_ms'] / 1000:.2f}s |", ""]
    return "\n".join(md)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    text = render(read_log(Path(a.log)))
    if a.write:
        out = Path(a.log).with_suffix(".md")
        out.write_text(text, encoding="utf-8")
        print(f"Wrote {out}")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)


if __name__ == "__main__":
    main()
