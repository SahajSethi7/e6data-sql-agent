import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.config import Config  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    c = replace(Config(), log_dir=tmp_path / "logs")
    if not (Path(c.data_dir) / "lineitem.parquet").exists():
        pytest.skip("TPC-H data not generated; run scripts/make_data.py")
    return c


@pytest.fixture
def db(cfg):
    from agent.tools import Database
    d = Database(cfg)
    yield d
    d.close()
