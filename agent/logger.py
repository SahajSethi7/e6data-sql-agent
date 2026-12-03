"""Structured run log: one JSONL file per run, one JSON object per event.

Design rules
- Append-only and flushed per event, so a crash still leaves a readable trail.
- Every event carries run_id, seq, wall-clock ts and ms since run start.
- The log never holds more of the data than the model saw (results are capped
  before they reach either), and never holds secrets.
- One file per run means parallel eval workers never interleave lines.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any


def _default(o: Any):
    if isinstance(o, Decimal):
        return float(o)
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if isinstance(o, Path):
        return str(o)
    if isinstance(o, (set, tuple)):
        return list(o)
    return repr(o)


class RunLogger:
    def __init__(self, log_dir: Path, run_id: str | None = None, tag: str = ""):
        self.run_id = run_id or uuid.uuid4().hex[:8]
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        name = f"{stamp}_{tag + '_' if tag else ''}{self.run_id}.jsonl"
        self.path = Path(log_dir) / "runs" / name
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8")
        self._t0 = time.perf_counter()
        self._seq = 0
        self._lock = threading.Lock()
        self.totals = {
            "llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0,
            "tool_calls": 0, "tool_errors": 0, "llm_retries": 0,
            "llm_ms": 0, "tool_ms": 0,
        }

    def elapsed_ms(self) -> int:
        return int((time.perf_counter() - self._t0) * 1000)

    def event(self, type_: str, **payload: Any) -> None:
        with self._lock:
            self._seq += 1
            rec = {
                "run_id": self.run_id,
                "seq": self._seq,
                "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "t_ms": self.elapsed_ms(),
                "type": type_,
                **payload,
            }
            self._fh.write(json.dumps(rec, default=_default, ensure_ascii=False) + "\n")
            self._fh.flush()

    # Convenience wrappers keep the event schema consistent across call sites.
    def llm_call(self, step: int, purpose: str, usage: dict, latency_ms: int, text: str,
                 calls: list[dict], finish_reason: str | None) -> None:
        self.totals["llm_calls"] += 1
        self.totals["input_tokens"] += usage.get("input", 0)
        self.totals["output_tokens"] += usage.get("output", 0)
        self.totals["thinking_tokens"] += usage.get("thinking", 0)
        self.totals["llm_ms"] += latency_ms
        self.event("llm_call", step=step, purpose=purpose, usage=usage, latency_ms=latency_ms,
                   text=text, calls=calls, finish_reason=finish_reason)

    def tool_call(self, step: int, name: str, args: dict, result: dict, latency_ms: int,
                  caller: str = "model") -> None:
        self.totals["tool_calls"] += 1
        self.totals["tool_ms"] += latency_ms
        if not result.get("ok", False):
            self.totals["tool_errors"] += 1
        self.event("tool_call", step=step, caller=caller, name=name, args=args,
                   result=result, latency_ms=latency_ms)

    def llm_retry(self, attempt: int, wait_s: float, error: str) -> None:
        self.totals["llm_retries"] += 1
        self.event("llm_retry", attempt=attempt, wait_s=round(wait_s, 2), error=error)

    def close(self) -> None:
        with self._lock:
            if not self._fh.closed:
                self._fh.close()


def read_log(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]
