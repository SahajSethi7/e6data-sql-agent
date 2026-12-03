"""Copy chosen eval runs (and single CLI runs) into logs/samples/, which is committed to git.

    python scripts/export_samples.py --evals <eval_id> ... --runs <log.jsonl> ...

Each eval's results.jsonl is rewritten to point at the copied run logs, so
summarize_runs.py and replay_grounding.py work on the samples exactly as on the
originals. Every run log is also rendered to Markdown for reading on GitHub.
Logs hold only what the model saw (synthetic TPC-H data, max 20 rows per query).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent.logger import read_log  # noqa: E402
from scripts.render_log import render  # noqa: E402

SAMPLES = ROOT / "logs" / "samples"


def copy_run(src: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    shutil.copyfile(src, dest)
    dest.with_suffix(".md").write_text(render(read_log(dest)), encoding="utf-8")
    return dest


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evals", nargs="*", default=[])
    ap.add_argument("--runs", nargs="*", default=[])
    a = ap.parse_args()
    for eval_id in a.evals:
        src = ROOT / "logs" / "evals" / eval_id
        out = SAMPLES / eval_id
        out.mkdir(parents=True, exist_ok=True)
        lines = []
        for line in (src / "results.jsonl").open(encoding="utf-8"):
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("log"):
                dest = copy_run(ROOT / rec["log"].replace("\\", "/"), out / "runs")
                rec["log"] = dest.relative_to(ROOT).as_posix()
            lines.append(json.dumps(rec, ensure_ascii=False))
        (out / "results.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        for f in ("meta.json", "summary.md"):
            if (src / f).exists():
                shutil.copyfile(src / f, out / f)
        print(f"exported {eval_id}: {len(lines)} runs")
    for run in a.runs:
        dest = copy_run(Path(run), SAMPLES / "cli")
        print(f"exported {dest.relative_to(ROOT).as_posix()}")


if __name__ == "__main__":
    main()
