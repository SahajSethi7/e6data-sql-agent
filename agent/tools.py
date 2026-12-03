"""Retrieval tools over the TPC-H Parquet files.

Every tool returns a dict and never raises: {"ok": True, ...} or {"ok": False, "error": ...}.
Errors are data the model can react to (fix a column name, rewrite a query), and the
loop never dies because DuckDB disliked a query.

Privacy: the model only ever sees schema, low-cardinality value lists, aggregates,
and at most `max_rows_to_model` rows per query with long text cells clipped.
"""
from __future__ import annotations

import threading
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

import duckdb

from .config import Config
from .guard import TABLES, GuardError, check_sql


def _cell(v: Any, max_chars: int) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, str) and len(v) > max_chars:
        return v[:max_chars] + "...[clipped]"
    return v


class Database:
    """One sandboxed, in-memory DuckDB connection whose views point at the Parquet files.

    Not thread-safe by design: each agent run (and each eval worker) opens its own.
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg
        data_dir = Path(cfg.data_dir).resolve()
        missing = [t for t in TABLES if not (data_dir / f"{t}.parquet").exists()]
        if missing:
            raise SystemExit(f"Missing Parquet files for {missing} in {data_dir}. Run scripts/make_data.py first.")
        self.con = duckdb.connect(":memory:")
        for t in TABLES:
            self.con.execute(f"CREATE VIEW {t} AS SELECT * FROM read_parquet('{(data_dir / f'{t}.parquet').as_posix()}')")
        # Layer 2 of read-only enforcement (layer 1 is guard.py).
        self.con.execute(f"SET allowed_directories=['{data_dir.as_posix()}']")
        self.con.execute("SET enable_external_access=false")
        self.con.execute("SET lock_configuration=true")
        self._columns = {
            t: [(r[0], r[1]) for r in self.con.execute(f"DESCRIBE {t}").fetchall()] for t in TABLES
        }

    # ---- raw execution -------------------------------------------------
    def execute(self, sql: str, limit: int | None) -> tuple[list[str], list[tuple], int]:
        """Run vetted SQL with a timeout. Returns (columns, rows[:limit], total_row_count)."""
        timer = threading.Timer(self.cfg.query_timeout_s, self.con.interrupt)
        timer.start()
        try:
            cur = self.con.execute(sql)
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
        finally:
            timer.cancel()
        return cols, (rows if limit is None else rows[:limit]), len(rows)

    def close(self) -> None:
        self.con.close()

    # ---- tools exposed to the model -------------------------------------
    def list_tables(self) -> dict:
        out = []
        for t in TABLES:
            n = self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            out.append({"table": t, "rows": n, "columns": len(self._columns[t])})
        return {"ok": True, "tables": out}

    def schema_overview(self) -> dict:
        """Every table with its row count and columns. Called by the harness, not the model."""
        out = []
        for t in TABLES:
            n = self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            out.append({"table": t, "rows": n,
                        "columns": [{"name": c, "type": ty} for c, ty in self._columns[t]]})
        return {"ok": True, "tables": out}

    def describe_table(self, table: str) -> dict:
        table = (table or "").strip().lower()
        if table not in self._columns:
            return {"ok": False, "error": f"Unknown table '{table}'. Tables: {', '.join(TABLES)}"}
        return {"ok": True, "table": table,
                "columns": [{"name": c, "type": ty} for c, ty in self._columns[table]]}

    def column_profile(self, table: str, column: str) -> dict:
        table = (table or "").strip().lower()
        column = (column or "").strip().lower()
        cols = dict(self._columns.get(table, []))
        if not cols:
            return {"ok": False, "error": f"Unknown table '{table}'. Tables: {', '.join(TABLES)}"}
        if column not in cols:
            return {"ok": False, "error": f"Unknown column '{column}' in {table}. Columns: {', '.join(cols)}"}
        ty = cols[column]
        # Identifiers were validated against the catalog above, so interpolation is safe.
        nulls, distinct = self.con.execute(
            f"SELECT count(*) - count({column}), count(DISTINCT {column}) FROM {table}").fetchone()
        prof: dict[str, Any] = {"ok": True, "table": table, "column": column, "type": ty,
                                "nulls": nulls, "distinct": distinct}
        if ty.startswith("VARCHAR"):
            if distinct <= self.cfg.max_distinct_to_reveal:
                vals = self.con.execute(f"SELECT DISTINCT {column} FROM {table} ORDER BY 1").fetchall()
                prof["values"] = [v[0] for v in vals]
            else:
                # Free text / identifiers: describe the shape, never the content.
                prof["values"] = "withheld (high-cardinality text)"
                prof["max_length"] = self.con.execute(f"SELECT max(length({column})) FROM {table}").fetchone()[0]
        else:
            lo, hi = self.con.execute(f"SELECT min({column}), max({column}) FROM {table}").fetchone()
            prof["min"], prof["max"] = _cell(lo, 40), _cell(hi, 40)
        return prof

    def run_sql(self, sql: str) -> dict:
        try:
            sql = check_sql(sql)
        except GuardError as e:
            return {"ok": False, "error": f"Rejected by SQL guard: {e}"}
        t0 = time.perf_counter()
        try:
            cols, rows, total = self.execute(sql, limit=self.cfg.max_rows_to_model)
        except duckdb.InterruptException:
            return {"ok": False, "error": f"Query timed out after {self.cfg.query_timeout_s:.0f}s."}
        except duckdb.Error as e:
            return {"ok": False, "error": f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"}
        mc = self.cfg.max_cell_chars
        return {
            "ok": True,
            "columns": cols,
            "rows": [[_cell(v, mc) for v in r] for r in rows],
            "row_count": total,
            "truncated": total > len(rows),
            "exec_ms": int((time.perf_counter() - t0) * 1000),
        }


# ---- tool specs (provider-neutral JSON schema) ---------------------------
TOOL_SPECS: list[dict] = [
    {"name": "list_tables",
     "description": "List the tables in the dataset with their row and column counts.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "describe_table",
     "description": "Get the column names and types of one table.",
     "parameters": {"type": "object", "properties": {"table": {"type": "string"}}, "required": ["table"]}},
    {"name": "column_profile",
     "description": ("Profile one column: null count, distinct count, min/max for numbers and dates, "
                     "and the full list of values for low-cardinality text columns (e.g. codes, segments, names of regions)."),
     "parameters": {"type": "object",
                    "properties": {"table": {"type": "string"}, "column": {"type": "string"}},
                    "required": ["table", "column"]}},
    {"name": "run_sql",
     "description": (f"Run one read-only DuckDB SELECT query against the tables. Returns columns, up to "
                     f"{Config().max_rows_to_model} rows, and the total row count. Use it to explore and to compute the answer."),
     "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}},
    {"name": "final_answer",
     "description": ("Finish. `answer` is a short plain-English answer with the key numbers. `sql` is the single "
                     "query whose result IS the answer (it will be re-run to verify). If the data cannot answer "
                     "the question, or the request is not a read-only question, set sql to an empty string and explain why in answer."),
     "parameters": {"type": "object",
                    "properties": {"answer": {"type": "string"}, "sql": {"type": "string"}},
                    "required": ["answer", "sql"]}},
]


def dispatch(db: Database, name: str, args: dict) -> dict:
    fns: dict[str, Callable[..., dict]] = {
        "list_tables": lambda: db.list_tables(),
        "schema_overview": lambda: db.schema_overview(),
        "describe_table": lambda: db.describe_table(args.get("table", "")),
        "column_profile": lambda: db.column_profile(args.get("table", ""), args.get("column", "")),
        "run_sql": lambda: db.run_sql(args.get("sql", "")),
    }
    if name not in fns:
        return {"ok": False, "error": f"Unknown tool '{name}'."}
    try:
        return fns[name]()
    except Exception as e:  # last-resort: a tool bug must not kill the run
        return {"ok": False, "error": f"Tool crashed: {type(e).__name__}: {e}"}
