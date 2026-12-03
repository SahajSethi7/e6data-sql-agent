from dataclasses import replace

from agent.tools import Database, dispatch


def test_list_and_describe(db):
    t = db.list_tables()
    assert t["ok"] and {x["table"] for x in t["tables"]} >= {"orders", "lineitem"}
    d = db.describe_table("ORDERS ")
    assert d["ok"] and any(c["name"] == "o_orderdate" for c in d["columns"])
    assert not db.describe_table("users")["ok"]


def test_profile_reveals_enums_but_withholds_free_text(db):
    seg = db.column_profile("customer", "c_mktsegment")
    assert seg["values"] == ["AUTOMOBILE", "BUILDING", "FURNITURE", "HOUSEHOLD", "MACHINERY"]
    name = db.column_profile("customer", "c_name")
    assert name["values"].startswith("withheld")
    assert not db.column_profile("customer", "c_name; drop table x")["ok"]


def test_run_sql_caps_rows_and_clips_cells(db):
    r = db.run_sql("SELECT o_orderkey, o_comment || o_comment || o_comment AS c FROM orders")
    assert r["ok"] and r["row_count"] == 150_000 and r["truncated"]
    assert len(r["rows"]) == db.cfg.max_rows_to_model
    assert all(len(row[1]) <= db.cfg.max_cell_chars + len("...[clipped]") for row in r["rows"])


def test_run_sql_errors_are_data_not_exceptions(db):
    assert "guard" in db.run_sql("DROP TABLE orders")["error"]
    assert not db.run_sql("SELECT nope FROM orders")["ok"]
    assert not dispatch(db, "no_such_tool", {})["ok"]


def test_engine_layer_blocks_file_access_even_if_guard_bypassed(db):
    import duckdb
    import pytest
    with pytest.raises(duckdb.Error):
        db.con.execute("COPY region TO 'leak.csv'")


def test_timeout(cfg):
    d = Database(replace(cfg, query_timeout_s=0.5))
    r = d.run_sql("SELECT count(*) FROM lineitem a, lineitem b WHERE a.l_comment < b.l_comment")
    d.close()
    assert not r["ok"] and "timed out" in r["error"]
