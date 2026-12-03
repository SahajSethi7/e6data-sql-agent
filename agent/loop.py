"""The agent loop: input -> retrieval -> plan -> tool loop -> verified output.

  1. Harness lists the tables (deterministic retrieval, logged like any tool call).
  2. Model writes a plan with tools disabled (so the plan always exists in the log).
  3. Model works with tools (mode=ANY) until it calls final_answer or a budget runs out.
  4. Harness re-runs the final SQL itself and records the result next to the answer.
     The answer is only "answered" if that re-run succeeds: the outcome we promise is
     "answer + the query that reproduces it", so we check the reproduction ourselves.
"""
from __future__ import annotations

import re
import time
import traceback
from dataclasses import dataclass, field
from typing import Any

from .config import Config
from .logger import RunLogger
from .prompts import EXECUTE_PROMPT, PLAN_PROMPT, system_prompt
from .tools import TOOL_SPECS, Database, dispatch

_NUM = re.compile(r"-?\d[\d,]*\.?\d*")


@dataclass
class RunResult:
    run_id: str
    question: str
    status: str
    answer: str = ""
    sql: str = ""
    result: dict = field(default_factory=dict)
    ungrounded_numbers: list[float] = field(default_factory=list)
    totals: dict = field(default_factory=dict)
    duration_ms: int = 0
    log_path: str = ""


_ORDINAL = re.compile(r"(?m)^\s*\d+[.)]\s")          # "1. Customer..." list markers
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _numbers(text: str) -> list[tuple[float, int, bool]]:
    """(value, decimals as written, followed by %) for each number in text."""
    out = []
    for m in _NUM.finditer(text or ""):
        tok = m.group(0).rstrip(".,")
        try:
            val = float(tok.replace(",", ""))
        except ValueError:
            continue
        decimals = len(tok.split(".")[1]) if "." in tok else 0
        pct = (text[m.end():m.end() + 1] == "%")
        out.append((val, decimals, pct))
    return out


def _cells(rows: list) -> tuple[list[float], set[str]]:
    nums, strs = [], set()
    for row in rows or []:
        for v in row:
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)):
                nums.append(float(v))
            elif isinstance(v, str):
                strs.add(v)
                nums += [n for n, _, _ in _numbers(v)]
    return nums, strs


def ungrounded_numbers(answer: str, result: dict, question: str = "",
                       seen_rows: list | None = None) -> list:
    """Numbers (and ISO dates) in the answer that the agent never had a source for.

    A number is grounded if it matches, at the precision written, any of:
      - a cell of the verified final result, its row count, or a column total;
      - a number in the question ("top 5", "in 1995");
      - a cell of any tool result the model saw during the run.
    List markers ("1.", "2.") are not numbers, and dates are matched as whole dates.
    Phase 2 fix: the first version only checked the final result cells, and in the
    baseline eval all 30 numbers it flagged were false positives (see DEBUG_NOTES.md).
    """
    rows = result.get("rows", [])
    nums, strs = _cells(rows)
    seen_nums, seen_strs = _cells(seen_rows or [])
    nums += seen_nums
    strs |= seen_strs
    nums.append(float(result.get("row_count", len(rows))))
    for col in zip(*rows) if rows else []:
        vals = [v for v in col if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if vals:
            nums.append(float(sum(vals)))
    nums += [n for n, _, _ in _numbers(question)]

    missing: list = []
    text = _ORDINAL.sub(" ", answer or "")
    for d in _ISO_DATE.findall(text):
        if d not in strs and d not in (question or ""):
            missing.append(d)
    text = _ISO_DATE.sub(" ", text)
    for n, d, pct in _numbers(text):
        tol = 0.5 * 10 ** -d + 1e-9
        cands = [(n, tol)] + ([(n / 100, tol / 100)] if pct else [])
        if not any(abs(x - c) <= t for x, t in cands for c in nums):
            missing.append(n)
    return missing


def run_agent(question: str, llm: Any, cfg: Config | None = None, db: Database | None = None,
              tag: str = "") -> RunResult:
    cfg = cfg or Config()
    log = RunLogger(cfg.log_dir, tag=tag)
    own_db = db is None
    status, answer, sql, verified = "no_final", "", "", {}
    seen_rows: list = []  # every result row the model saw, for grounding the final answer
    try:
        db = db or Database(cfg)
        sys_prompt = system_prompt(cfg.schema_card)
        log.event("run_start", question=question, model=llm.model_name, config=cfg.public(),
                  config_fingerprint=cfg.fingerprint(), system_prompt=sys_prompt,
                  tools=[t["name"] for t in TOOL_SPECS])

        # 1. deterministic retrieval of the catalog (with every column if the schema card is on)
        t0 = time.perf_counter()
        first_tool = "schema_overview" if cfg.schema_card else "list_tables"
        catalog = dispatch(db, first_tool, {})
        log.tool_call(0, first_tool, {}, catalog, int((time.perf_counter() - t0) * 1000), caller="harness")
        if cfg.schema_card:
            title = "Schema (every table, row count, columns)"
            catalog_txt = "\n".join(
                f"- {t['table']} ({t['rows']:,} rows): " + ", ".join(f"{c['name']} {c['type']}" for c in t["columns"])
                for t in catalog.get("tables", []))
        else:
            title = "Tables available (from list_tables)"
            catalog_txt = "\n".join(f"- {t['table']} ({t['rows']:,} rows, {t['columns']} columns)"
                                    for t in catalog.get("tables", []))

        session = llm.session(sys_prompt, TOOL_SPECS, on_retry=log.llm_retry)

        # 2. plan (tools off)
        session.add_user(PLAN_PROMPT.format(question=question, catalog_title=title, catalog=catalog_txt))
        turn = session.generate(use_tools=False)
        log.llm_call(0, "plan", turn.usage, turn.latency_ms, turn.text, [], turn.finish_reason)
        log.event("plan", step=0, text=turn.text)
        session.add_user(EXECUTE_PROMPT)

        # 3. tool loop
        final_args = None
        for step in range(1, cfg.max_steps + 1):
            turn = session.generate(use_tools=True)
            log.llm_call(step, "act", turn.usage, turn.latency_ms, turn.text,
                         [{"name": c.name, "args": c.args} for c in turn.calls], turn.finish_reason)
            if not turn.calls:
                session.add_user("You must call a tool. If you are done, call final_answer.")
                continue
            results = []
            for i, call in enumerate(turn.calls):
                if call.name == "final_answer":
                    final_args = call.args
                    ignored = [c.name for c in turn.calls[i + 1:]]
                    if ignored:
                        log.event("calls_ignored_after_final", step=step, names=ignored)
                    break
                t0 = time.perf_counter()
                res = dispatch(db, call.name, call.args)
                log.tool_call(step, call.name, call.args, res, int((time.perf_counter() - t0) * 1000))
                results.append((call, res))
                if res.get("ok") and isinstance(res.get("rows"), list):
                    seen_rows.extend(res["rows"])
            if final_args is not None:
                break
            session.add_tool_results(results)
            spent = log.totals["input_tokens"] + log.totals["output_tokens"] + log.totals["thinking_tokens"]
            if spent > cfg.max_total_tokens:
                status = "token_budget"
                log.event("budget_exceeded", step=step, tokens=spent, limit=cfg.max_total_tokens)
                break
        else:
            status = "max_steps"
            log.event("budget_exceeded", step=cfg.max_steps, reason="max_steps")

        # 4. verify the final query by re-running it ourselves
        if final_args is not None:
            answer = str(final_args.get("answer", "")).strip()
            sql = str(final_args.get("sql", "") or "").strip()
            if not sql:
                status = "declined"
            else:
                verified = db.run_sql(sql)
                log.tool_call(-1, "run_sql", {"sql": sql}, verified, verified.get("exec_ms", 0), caller="verifier")
                status = "answered" if verified.get("ok") else "final_sql_error"
    except Exception as e:
        status = "llm_error" if type(e).__module__.startswith("google") else "crashed"
        log.event("error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc(limit=6))
    finally:
        ungrounded = ungrounded_numbers(answer, verified, question, seen_rows) if status == "answered" else []
        if final_args is not None or status in ("answered", "declined", "final_sql_error"):
            log.event("final", status=status, answer=answer, sql=sql,
                      result=verified, ungrounded_numbers=ungrounded)
        duration = log.elapsed_ms()
        log.event("run_end", status=status, duration_ms=duration, totals=log.totals)
        log.close()
        if own_db and db is not None:
            db.close()
    return RunResult(run_id=log.run_id, question=question, status=status, answer=answer, sql=sql,
                     result=verified, ungrounded_numbers=ungrounded, totals=dict(log.totals),
                     duration_ms=duration, log_path=str(log.path))
