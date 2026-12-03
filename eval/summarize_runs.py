"""Aggregate an eval run's logs into the table Phase 2 starts from.

    python eval/summarize_runs.py logs/evals/<eval_id>
    python eval/summarize_runs.py logs/evals/<after> --baseline logs/evals/<before>

Reports: accuracy by category, every failure with its log, where time and tokens go
(plan vs act steps, thinking share), tool error rates and top error messages,
repeated identical tool calls within a run, step counts and budget hits.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent.logger import read_log  # noqa: E402


def load(eval_dir: Path) -> list[dict]:
    with (eval_dir / "results.jsonl").open(encoding="utf-8") as fh:
        return [json.loads(l) for l in fh if l.strip()]


def _log_path(rec: dict) -> Path | None:
    if not rec.get("log"):
        return None
    p = Path(rec["log"].replace("\\", "/"))  # logs written on Windows, read anywhere
    return p if p.is_absolute() else ROOT / p


def _err_key(msg: str) -> str:
    msg = re.sub(r"'[^']*'|\"[^\"]*\"", "'…'", msg)
    msg = re.sub(r"\d+", "N", msg)
    return msg[:110]


def summarize(eval_dir: Path, baseline: Path | None = None) -> str:
    recs = load(eval_dir)
    meta = json.loads((eval_dir / "meta.json").read_text())
    md = [f"# Eval summary: {meta['eval_id']}", "",
          f"Model `{meta['model']}`, config `{meta['config_fingerprint']}`, {len(recs)} runs.", ""]

    # accuracy
    by_cat = defaultdict(lambda: [0, 0])
    for r in recs:
        by_cat[r["category"]][0] += r["correct"]
        by_cat[r["category"]][1] += 1
    n_ok = sum(r["correct"] for r in recs)
    md += [f"## Accuracy: {n_ok}/{len(recs)} ({100 * n_ok / max(len(recs), 1):.0f}%)", "",
           "| category | correct | total |", "|---|---|---|"]
    md += [f"| {c} | {a} | {b} |" for c, (a, b) in sorted(by_cat.items())]

    # failures
    fails = [r for r in recs if not r["correct"]]
    md += ["", f"## Failures ({len(fails)})", "", "| id | status | reason | log |", "|---|---|---|---|"]
    md += [f"| {r['id']} | {r.get('status')} | {r['reason'][:90]} | `{r.get('log', '')}` |"
           for r in sorted(fails, key=lambda r: r["id"])]

    # per-run log mining
    tool_n, tool_err, err_msgs = Counter(), Counter(), Counter()
    tok_by_purpose = Counter()
    steps, dup_runs, budget_hits, retries, ungrounded = [], [], [], 0, []
    durations, tokens, requests = [], [], 0
    for r in recs:
        p = _log_path(r)
        if not p or not p.exists():
            continue
        ev = read_log(p)
        seen = Counter()
        max_step = 0
        for e in ev:
            if e["type"] == "tool_call" and e["caller"] == "model":
                tool_n[e["name"]] += 1
                key = (e["name"], json.dumps(e["args"], sort_keys=True))
                seen[key] += 1
                if not e["result"].get("ok"):
                    tool_err[e["name"]] += 1
                    err_msgs[_err_key(e["result"].get("error", ""))] += 1
            elif e["type"] == "llm_call":
                u = e["usage"]
                tok_by_purpose[e["purpose"] + ":input"] += u.get("input", 0)
                tok_by_purpose[e["purpose"] + ":output"] += u.get("output", 0)
                tok_by_purpose[e["purpose"] + ":thinking"] += u.get("thinking", 0)
                max_step = max(max_step, e["step"])
            elif e["type"] == "budget_exceeded":
                budget_hits.append(r["id"])
            elif e["type"] == "llm_retry":
                retries += 1
            elif e["type"] == "run_end":
                durations.append(e["duration_ms"] / 1000)
                t = e["totals"]
                tokens.append(t["input_tokens"] + t["output_tokens"] + t["thinking_tokens"])
                requests += t["llm_calls"] + t["llm_retries"]
        steps.append(max_step)
        dups = {k: v for k, v in seen.items() if v > 1}
        if dups:
            dup_runs.append((r["id"], sum(v - 1 for v in dups.values()), sorted({k[0] for k in dups})))
        if r.get("ungrounded_numbers"):
            ungrounded.append((r["id"], r["ungrounded_numbers"]))

    if durations:
        md += ["", "## Cost", "",
               f"- Wall time per run: median {st.median(durations):.1f}s, max {max(durations):.1f}s",
               f"- Tokens per run: median {st.median(tokens):,.0f}, max {max(tokens):,}, total {sum(tokens):,}",
               f"- Act steps per run: median {st.median(steps):.0f}, max {max(steps)}",
               f"- LLM retries (rate limits etc.): {retries}",
               f"- LLM requests against the daily quota: {requests} (calls + retries)", "",
               "| tokens by step type | input | output | thinking |", "|---|---|---|---|"]
        for purpose in ("plan", "act"):
            md.append(f"| {purpose} | {tok_by_purpose[purpose + ':input']:,} | "
                      f"{tok_by_purpose[purpose + ':output']:,} | {tok_by_purpose[purpose + ':thinking']:,} |")
    md += ["", "## Tools", "", "| tool | calls | errors | error rate |", "|---|---|---|---|"]
    md += [f"| {t} | {n} | {tool_err[t]} | {100 * tool_err[t] / n:.0f}% |" for t, n in tool_n.most_common()]
    if err_msgs:
        md += ["", "Top tool errors:", ""] + [f"- ({n}x) `{m}`" for m, n in err_msgs.most_common(8)]
    md += ["", f"## Repeated identical tool calls within a run ({len(dup_runs)} runs)", ""]
    md += [f"- {i}: {n} repeat(s) of {names}" for i, n, names in dup_runs] or ["- none"]
    md += ["", f"## Budget hits: {budget_hits or 'none'}", "",
           f"## Answers with numbers not found in the verified result ({len(ungrounded)})", ""]
    md += [f"- {i}: {nums}" for i, nums in ungrounded] or ["- none"]

    if baseline:
        before = {(r["id"], r["rep"]): r for r in load(baseline)}
        b_ok = sum(r["correct"] for r in before.values())
        md += ["", f"## Versus baseline `{baseline.name}`: {b_ok}/{len(before)} -> {n_ok}/{len(recs)}", "",
               "| id | before | after |", "|---|---|---|"]
        for r in sorted(recs, key=lambda r: r["id"]):
            b = before.get((r["id"], r["rep"]))
            if b and b["correct"] != r["correct"]:
                md.append(f"| {r['id']} | {'PASS' if b['correct'] else 'FAIL'} | {'PASS' if r['correct'] else 'FAIL'} |")
    return "\n".join(md)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("eval_dir")
    ap.add_argument("--baseline")
    a = ap.parse_args()
    d = Path(a.eval_dir)
    text = summarize(d, Path(a.baseline) if a.baseline else None)
    (d / "summary.md").write_text(text, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    print(f"\n(written to {d / 'summary.md'})")


if __name__ == "__main__":
    main()
