"""Execution-based comparison of an agent's query result against the gold result.

Rules (chosen to accept answers a human grader would accept, and nothing looser):
- Same number of rows.
- Every gold column must be matched by a distinct agent column. Extra agent columns
  are fine (e.g. the agent also returned the count used for ranking).
- Rows must pair up: as sequences when `ordered`, otherwise as multisets.
- Numbers match if equal to 1e-6 relative, or if the agent value is the gold value
  rounded to the agent's precision (>= 2 decimals), so ROUND(x, 2) is accepted but
  rounding 15.5 days to 16 is not.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from decimal import Decimal
from itertools import permutations
from typing import Any


def norm(v: Any) -> Any:
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, str):
        return v.strip()
    return v


def _decimals(x: float) -> int:
    s = repr(float(x))
    return len(s.split(".")[1]) if "." in s and "e" not in s else 0


def val_eq(g: Any, a: Any) -> bool:
    g, a = norm(g), norm(a)
    if isinstance(g, (int, float)) and isinstance(a, (int, float)):
        if math.isclose(g, a, rel_tol=1e-6, abs_tol=1e-9):
            return True
        d = _decimals(a)
        return d >= 2 and round(g, d) == round(a, d)
    if isinstance(g, str) and isinstance(a, str):
        return g == a
    if g is None or a is None:
        return g is a
    return str(g) == str(a)


def _rows_match(g_rows, a_rows, mapping, ordered: bool) -> bool:
    if ordered:
        return all(all(val_eq(gr[gi], ar[ai]) for gi, ai in mapping) for gr, ar in zip(g_rows, a_rows))
    unused = list(range(len(a_rows)))
    for gr in g_rows:
        for k, j in enumerate(unused):
            if all(val_eq(gr[gi], a_rows[j][ai]) for gi, ai in mapping):
                unused.pop(k)
                break
        else:
            return False
    return True


def compare(gold_rows: list[tuple], agent_rows: list[tuple], ordered: bool = False) -> tuple[bool, str]:
    if len(gold_rows) != len(agent_rows):
        return False, f"row count {len(agent_rows)} != gold {len(gold_rows)}"
    if not gold_rows:
        return True, "both empty"
    ng, na = len(gold_rows[0]), len(agent_rows[0])
    if na < ng:
        return False, f"agent returned {na} columns, gold needs {ng}"
    # Candidate agent columns for each gold column, by column-level multiset match.
    def col_ok(gi: int, ai: int) -> bool:
        gv = [r[gi] for r in gold_rows]
        av = [r[ai] for r in agent_rows]
        if ordered:
            return all(val_eq(x, y) for x, y in zip(gv, av))
        key = lambda v: (str(type(norm(v))), norm(v) if norm(v) is not None else "")
        try:
            return all(val_eq(x, y) for x, y in zip(sorted(gv, key=key), sorted(av, key=key)))
        except TypeError:
            return False
    cands = [[ai for ai in range(na) if col_ok(gi, ai)] for gi in range(ng)]
    for gi, c in enumerate(cands):
        if not c:
            return False, f"no agent column matches gold column {gi + 1}"
    # Try assignments (tiny search: gold has <= 3 columns in practice).
    for combo in permutations(range(na), ng):
        if all(combo[gi] in cands[gi] for gi in range(ng)):
            mapping = list(enumerate(combo))
            if _rows_match(gold_rows, agent_rows, mapping, ordered):
                return True, "match"
    return False, "columns match individually but rows pair up differently"
