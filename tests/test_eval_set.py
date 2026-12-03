"""The eval set itself is tested: every gold query must pass the guard and run."""
from pathlib import Path

import yaml

from agent.guard import check_sql

QS = yaml.safe_load((Path(__file__).resolve().parent.parent / "eval" / "questions.yaml").read_text(encoding="utf-8"))


def test_ids_unique_and_shape():
    ids = [q["id"] for q in QS]
    assert len(ids) == len(set(ids)) and len(ids) >= 20
    for q in QS:
        assert ("gold_sql" in q) != (q.get("expect") == "declined")


def test_gold_queries_run(db):
    for q in QS:
        if "gold_sql" in q:
            db.execute(check_sql(q["gold_sql"]), limit=1)
