"""Generate the TPC-H dataset as Parquet files under data/tpch/.

Uses tpchgen-cli (a pip-installable Rust port of dbgen), so no network access
beyond the package install is needed and the data is identical on every machine.
Scale factor 0.1 = ~100 MB of raw data, ~600k line items: big enough that a bad
join is visibly wrong, small enough that every query finishes in well under a second.
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "tpch"
TABLES = ["region", "nation", "customer", "supplier", "part", "partsupp", "orders", "lineitem"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", default="0.1", help="TPC-H scale factor (default 0.1)")
    ap.add_argument("--force", action="store_true", help="regenerate even if files exist")
    args = ap.parse_args()

    if not args.force and all((OUT / f"{t}.parquet").exists() for t in TABLES):
        print(f"Data already present in {OUT} (use --force to regenerate).")
        return

    exe = shutil.which("tpchgen-cli")
    if exe is None:
        sys.exit("tpchgen-cli not found. Run `uv sync` (or `pip install tpchgen-cli`) first.")
    OUT.mkdir(parents=True, exist_ok=True)
    subprocess.run([exe, "parquet", "-s", str(args.scale), f"--output-dir={OUT}"], check=True)

    import duckdb

    con = duckdb.connect()
    for t in TABLES:
        n = con.execute(f"SELECT count(*) FROM read_parquet('{(OUT / f'{t}.parquet').as_posix()}')").fetchone()[0]
        print(f"  {t:<9} {n:>9,} rows")
    print(f"Wrote TPC-H SF{args.scale} to {OUT}")


if __name__ == "__main__":
    main()
