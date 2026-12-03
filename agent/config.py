"""All tunables in one place. Values come from the environment (.env) with safe defaults.

Nothing secret is ever copied into a log: `Config.public()` is what run logs record.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Config:
    # Google's models page (Dec 2026) recommends 3.8 Flash or 3.5 Flash-Lite for new projects.
    # Flash-Lite chosen after scripts/check_model.py on 1 Dec 2026: 1.4 s per call vs 57 s (3.7 Flash)
    # and 503/504s on 3.5/3.6/3.8 Flash under load. Keep one model fixed across before/after evals.
    model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", ROOT / "data" / "tpch")))
    log_dir: Path = field(default_factory=lambda: Path(os.getenv("LOG_DIR", ROOT / "logs")))
    # Agent budget: a run stops when either limit is hit, so a confused model can't loop forever.
    max_steps: int = int(os.getenv("MAX_STEPS", "10"))
    max_total_tokens: int = int(os.getenv("MAX_TOTAL_TOKENS", "80000"))
    # What the model (and therefore the log) may see of a query result.
    max_rows_to_model: int = int(os.getenv("MAX_ROWS_TO_MODEL", "20"))
    max_cell_chars: int = int(os.getenv("MAX_CELL_CHARS", "80"))
    # Distinct values are only revealed for text columns with at most this many values (enum-like).
    max_distinct_to_reveal: int = int(os.getenv("MAX_DISTINCT_TO_REVEAL", "25"))
    # Phase 2 feature: put every table's columns in the first prompt instead of making the
    # model discover them one describe_table call at a time. SCHEMA_CARD=0 restores the baseline.
    schema_card: bool = os.getenv("SCHEMA_CARD", "1") not in ("0", "false", "False")
    query_timeout_s: float = float(os.getenv("QUERY_TIMEOUT_S", "15"))
    # LLM transport
    llm_rpm: int = int(os.getenv("LLM_RPM", "12"))  # 80% of Flash-Lite's 15 RPM free limit
    llm_max_retries: int = int(os.getenv("LLM_MAX_RETRIES", "5"))
    # None = provider default. Google strongly recommends 1.0 (the default) for Gemini 3 models;
    # lower values can degrade reasoning. Run-to-run variance is measured with run_eval --repeat.
    temperature: float | None = (float(os.environ["TEMPERATURE"]) if os.getenv("TEMPERATURE") else None)
    # Optional: minimal | low | medium | high (Gemini 3 default is high). Trades thinking tokens for quality.
    thinking_level: str | None = os.getenv("THINKING_LEVEL") or None

    def public(self) -> dict:
        d = {k: (str(v) if isinstance(v, Path) else v) for k, v in asdict(self).items()}
        d["data_dir"] = Path(d["data_dir"]).name  # don't leak local absolute paths into shareable logs
        d["log_dir"] = Path(d["log_dir"]).name
        return d

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(self.public(), sort_keys=True).encode()).hexdigest()[:10]


def api_key() -> str:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key or key.startswith("your-"):
        raise SystemExit("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
    return key
