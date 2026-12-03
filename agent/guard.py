"""SQL guard: the first of two read-only layers.

Layer 1 (here): parse with sqlglot and allow exactly one read-only query.
Layer 2 (tools.py): DuckDB itself runs with external access disabled, file reads
limited to the data directory, and configuration locked. If the parser is fooled,
the engine still refuses to write files or read anything outside data/.

Parsing beats keyword regexes: a regex on "DELETE" rejects
`SELECT ... WHERE comment LIKE '%delete%'` and misses comment/whitespace tricks.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp

# Table functions that touch the filesystem or run nested SQL text.
_BLOCKED_FUNCTIONS = {
    "read_csv", "read_csv_auto", "read_parquet", "parquet_scan", "read_json", "read_json_auto",
    "read_json_objects", "read_ndjson", "read_text", "read_blob", "glob", "sniff_csv",
    "query", "query_table", "parquet_metadata", "parquet_schema", "iceberg_scan", "delta_scan",
}
TABLES = ("region", "nation", "customer", "supplier", "part", "partsupp", "orders", "lineitem")
_ALLOWED_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.With, exp.Subquery)


class GuardError(ValueError):
    """Raised with a message that is safe and useful to show the model."""


def check_sql(sql: str) -> str:
    """Return the normalised SQL if it is a single read-only query, else raise GuardError."""
    if not sql or not sql.strip():
        raise GuardError("Empty SQL.")
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except sqlglot.errors.ParseError as e:
        # Let DuckDB produce the real syntax error later? No: unparseable SQL can't be vetted.
        raise GuardError(f"Could not parse SQL: {str(e).splitlines()[0][:200]}") from None
    if len(statements) != 1:
        raise GuardError(f"Exactly one statement is allowed, got {len(statements)}.")
    stmt = statements[0]
    if not isinstance(stmt, _ALLOWED_ROOTS):
        raise GuardError(f"Only read-only SELECT queries are allowed (got {stmt.key.upper()}).")
    cte_names = {c.alias_or_name.lower() for c in stmt.find_all(exp.CTE)}
    for node in stmt.walk():
        if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop,
                             exp.Alter, exp.Command, exp.Copy, exp.Set, exp.Pragma)):
            raise GuardError(f"Statement type {node.key.upper()} is not allowed.")
        if isinstance(node, (exp.Anonymous, exp.Func)):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if name in _BLOCKED_FUNCTIONS:
                raise GuardError(f"Function {name}() is not allowed; query the tables by name.")
        if isinstance(node, exp.Table) and isinstance(node.this, (exp.Identifier, exp.Literal)):
            # Allowlist, not denylist: DuckDB reads `FROM 'file.parquet'` as a file path,
            # and sqlglot parses that as a quoted identifier, so only known names pass.
            name = node.name.lower()
            if node.catalog or node.db.lower() not in ("", "main") or (name not in TABLES and name not in cte_names):
                raise GuardError(f"Unknown table '{node.sql(dialect='duckdb')}'. Tables: {', '.join(TABLES)}.")
    return sql.strip().rstrip(";")
