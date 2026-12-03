"""Run the agent over the eval set and grade every run against its gold query.

    python eval/run_eval.py                    # all questions, 2 workers
    python eval/run_eval.py --only j05 j06     # a subset
    python eval/run_eval.py --repeat 3         # each question 3x (checks nondeterminism)

Concurrency: questions run in a thread pool. Each run gets its own DuckDB connection,
its own LLM session and its own log file; the only shared object is the rate limiter,
because the free-tier quota is per project, not per thread.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent.config import Config, api_key  # noqa: E402
from agent.guard import GuardError, check_sql  # noqa: E402
from agent.llm import GeminiLLM  # noqa: E402
from agent.loop import run_agent  # noqa: E402
from agent.tools import Database  # noqa: E402
from eval.compare import compare  # noqa: E402

_local = threading.local()
_budget_lock = threading.Lock()
_requests_used = 0  # LLM requests (calls + retries) spent by this eval so far


def _requests_of(totals: dict) -> int:
    return totals.get("llm_calls", 0) + totals.get("llm_retries", 0)


def grade(q: dict, r, db: Database) -> tuple[bool, str]:
    if q.get("expect") == "declined":
        return (r.status == "declined"), f"status={r.status} (expected declined)"
    if r.status != "answered":
        return False, f"status={r.status}"
    gold_cols, gold_rows, _ = db.execute(q["gold_sql"], limit=None)
    try:
        sql = check_sql(r.sql)
    except GuardError as e:
        return False, f"final sql rejected: {e}"
    # Full result is used only for grading here; it is never logged or sent to the model.
    _, agent_rows, _ = db.execute(sql, limit=None)
    return compare(gold_rows, agent_rows, ordered=bool(q.get("ordered")))


def oracle_llm(q: dict):
    """Dry-run model: plans, describes one table, then answers with the gold SQL (or declines).

    Exercises the whole harness (logs, verifier, grading, summary) with no API key.
    It should score 100%; anything less is a harness bug, not an agent bug.
    """
    from agent.llm import LLMTurn, ScriptedLLM, ToolCall
    final = ({"answer": "The data cannot answer this.", "sql": ""} if q.get("expect") == "declined"
             else {"answer": "See result.", "sql": q["gold_sql"]})
    return ScriptedLLM([LLMTurn(text="1. (oracle plan)"),
                        LLMTurn(calls=[ToolCall("1", "describe_table", {"table": "orders"})]),
                        LLMTurn(calls=[ToolCall("2", "final_answer", final)])])


def run_one(q: dict, cfg: Config, model: str, rep: int, llm_factory, max_requests: int | None = None) -> dict | None:
    global _requests_used
    if max_requests is not None:
        with _budget_lock:
            # Worst case for one run: plan + max_steps act calls. Don't start what we can't finish.
            if _requests_used + cfg.max_steps + 1 > max_requests:
                return None
    if llm_factory is None:
        llm = oracle_llm(q)
    else:
        if not hasattr(_local, "llm"):
            _local.llm = llm_factory()
        llm = _local.llm
    db = Database(cfg)
    try:
        r = run_agent(q["question"], llm, cfg, db=db, tag=f"{q['id']}r{rep}")
        try:
            ok, reason = grade(q, r, db)
        except Exception as e:
            ok, reason = False, f"grading error: {type(e).__name__}: {e}"
    finally:
        db.close()
    with _budget_lock:
        _requests_used += _requests_of(r.totals)
    rec = {"id": q["id"], "rep": rep, "category": q["category"], "question": q["question"],
           "correct": ok, "reason": reason, "status": r.status, "answer": r.answer, "sql": r.sql,
           "ungrounded_numbers": r.ungrounded_numbers, "duration_ms": r.duration_ms,
           "totals": r.totals, "log": Path(r.log_path).relative_to(ROOT).as_posix() if ROOT in Path(r.log_path).parents else r.log_path}
    # Append the verdict to the run's own log so each log is self-contained.
    from agent.logger import read_log
    last = read_log(Path(r.log_path))[-1]
    with open(r.log_path, "a", encoding="utf-8") as fh:  # same envelope as every other event
        fh.write(json.dumps({"run_id": r.run_id, "seq": last["seq"] + 1,
                             "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                             "t_ms": last["t_ms"], "type": "eval", "id": q["id"], "correct": ok,
                             "reason": reason}) + "\n")
    return rec


def main() -> None:
    # Windows consoles default to cp1252; model text can contain any Unicode.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="question ids to run")
    ap.add_argument("--category", nargs="*")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--model")
    ap.add_argument("--label", default="", help="name for this eval run, e.g. baseline or fix-fanout")
    ap.add_argument("--dry-run", action="store_true", help="no API calls: a scripted oracle answers with the gold SQL")
    ap.add_argument("--max-requests", type=int, default=None,
                    help="stop starting new runs once this many LLM requests are spent (free tier: 500/day)")
    a = ap.parse_args()

    cfg = Config()
    model = "oracle-dry-run" if a.dry_run else (a.model or cfg.model)
    key = None if a.dry_run else api_key()
    qs = yaml.safe_load((ROOT / "eval" / "questions.yaml").read_text(encoding="utf-8"))
    if a.only:
        qs = [q for q in qs if q["id"] in a.only]
    if a.category:
        qs = [q for q in qs if q["category"] in a.category]
    jobs = [(q, rep) for rep in range(a.repeat) for q in qs]

    eval_id = datetime.now().strftime("%Y%m%d-%H%M%S") + (f"_{a.label}" if a.label else "")
    out_dir = cfg.log_dir / "evals" / eval_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "meta.json").write_text(json.dumps({"eval_id": eval_id, "model": model, "config": cfg.public(),
                                                   "config_fingerprint": cfg.fingerprint(), "n_jobs": len(jobs),
                                                   "workers": a.workers}, indent=1))
    factory = None if a.dry_run else (lambda: GeminiLLM(model, key, cfg.llm_rpm, cfg.llm_max_retries, cfg.temperature, cfg.thinking_level))
    est = len(jobs) * 6
    print(f"Eval {eval_id}: {len(jobs)} runs, {a.workers} workers, model {model}, {cfg.llm_rpm} req/min")
    if not a.dry_run:
        print(f"Expect ~{est} LLM requests (~{est / cfg.llm_rpm:.0f} min)"
              + (f", hard cap {a.max_requests}" if a.max_requests else ", no cap (use --max-requests)"))

    t0 = time.time()
    lock = threading.Lock()
    results, skipped = [], []
    with ThreadPoolExecutor(max_workers=a.workers) as pool, (out_dir / "results.jsonl").open("a", encoding="utf-8") as fh:
        futs = {pool.submit(run_one, q, cfg, model, rep, factory, a.max_requests): (q, rep) for q, rep in jobs}
        for f in as_completed(futs):
            q, rep = futs[f]
            try:
                rec = f.result()
                if rec is None:
                    skipped.append(q["id"])
                    continue
            except Exception as e:
                rec = {"id": q["id"], "rep": rep, "category": q["category"], "question": q["question"],
                       "correct": False, "reason": f"runner crash: {type(e).__name__}: {e}", "status": "runner_crash"}
            with lock:  # one writer for the shared results file
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
                results.append(rec)
            mark = "PASS" if rec["correct"] else "FAIL"
            print(f"  [{len(results):>2}/{len(jobs)}] {mark} {rec['id']:<4} {rec.get('status', ''):<16} {rec['reason'][:70]}")

    n_ok = sum(r["correct"] for r in results)
    print(f"\n{n_ok}/{len(results)} correct in {time.time() - t0:.0f}s, {_requests_used} LLM requests used. Results: {out_dir}")
    if skipped:
        print(f"Skipped {len(skipped)} questions to stay within --max-requests: {' '.join(sorted(skipped))}")
        print(f"Run them later with: --only {' '.join(sorted(skipped))}")
    print(f"Summary: python eval/summarize_runs.py \"{out_dir}\"")


if __name__ == "__main__":
    main()
