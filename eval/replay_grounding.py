"""Replay the answer-grounding check over an existing eval's logs. Costs zero API requests.

    python eval/replay_grounding.py logs/evals/<eval_id>

1. False alarms: runs the v1 checker (final-result cells only) and the current one on
   every answered run, and counts flagged numbers.
2. Recall: plants one wrong number in each answer (the largest figure, scaled by 1.07)
   and counts how many plants the current checker catches. A fix that only silences
   warnings would score 0 here.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent.logger import read_log  # noqa: E402
from agent.loop import _NUM, _numbers, ungrounded_numbers  # noqa: E402


def ungrounded_v1(answer: str, result: dict) -> list[float]:
    """The baseline version, kept verbatim for the before/after comparison."""
    rows = result.get("rows", [])
    cells = [float(v) for row in rows for v in row if isinstance(v, (int, float)) and not isinstance(v, bool)]
    cells += [n for row in rows for v in row if isinstance(v, str) for n, _, _ in _numbers(v)]
    missing = []
    for n, d, pct in _numbers(answer):
        tol = 0.5 * 10 ** -d + 1e-9
        candidates = [n, n / 100] if pct else [n]
        if not any(abs(x - c) <= tol * (0.01 if (pct and x == n / 100) else 1) for x in candidates for c in cells):
            missing.append(n)
    return missing


def plant(answer: str) -> str | None:
    """Replace the largest number in the answer with a value 7% higher, same formatting."""
    best = None
    for m in _NUM.finditer(answer):
        tok = m.group(0).rstrip(".,")
        try:
            v = float(tok.replace(",", ""))
        except ValueError:
            continue
        if abs(v) >= 10 and (best is None or abs(v) > abs(best[1])):
            best = (m.start(), v, tok)
    if best is None:
        return None
    start, v, tok = best
    d = len(tok.split(".")[1]) if "." in tok else 0
    new = f"{v * 1.07:,.{d}f}" if "," in tok else f"{v * 1.07:.{d}f}"
    return answer[:start] + new + answer[start + len(tok):]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    eval_dir = Path(sys.argv[1])
    recs = [json.loads(l) for l in (eval_dir / "results.jsonl").open(encoding="utf-8") if l.strip()]
    v1_runs = v1_nums = v2_runs = v2_nums = planted = caught = 0
    answered = 0
    for r in recs:
        if r.get("status") != "answered":
            continue
        ev = read_log(ROOT / r["log"].replace("\\", "/"))
        final = next(e for e in ev if e["type"] == "final")
        seen = [row for e in ev if e["type"] == "tool_call" and e["caller"] == "model" and e["result"].get("ok")
                for row in e["result"].get("rows", [])]
        answered += 1
        a1 = ungrounded_v1(final["answer"], final["result"])
        a2 = ungrounded_numbers(final["answer"], final["result"], r["question"], seen)
        v1_runs += bool(a1); v1_nums += len(a1)
        v2_runs += bool(a2); v2_nums += len(a2)
        if a2:
            print(f"  still flagged {r['id']}: {a2}")
        bad = plant(final["answer"])
        if bad:
            planted += 1
            if ungrounded_numbers(bad, final["result"], r["question"], seen):
                caught += 1
            else:
                print(f"  missed plant in {r['id']}: {bad[:120]}")
    print(f"\nAnswered runs: {answered}")
    print(f"v1 (baseline) checker: {v1_nums} numbers flagged in {v1_runs} runs")
    print(f"v2 (fixed) checker:    {v2_nums} numbers flagged in {v2_runs} runs")
    print(f"Planted wrong numbers caught by v2: {caught}/{planted}")


if __name__ == "__main__":
    main()
