# Dev log: where a coding assistant was used, and what it got wrong

The brief asks for this. Keep adding to it.

| When | What the assistant (Claude) did | What it got wrong / what I changed |
|---|---|---|
| Day 1 | Drafted the whole first version: data script, tools, guard, loop, logger, eval harness, tests | See below |
| Day 1 | Answer-grounding check (`ungrounded_numbers`) | Used a 0.5% relative tolerance, so "2,987 customers" passed against a true 2,977. Caught by a scripted smoke test; changed to "equal at the precision the answer states". |
| Day 1 | SQL guard | Missed `SELECT * FROM 'data/tpch/orders.parquet'`: sqlglot parses a quoted path as an identifier, so the literal-path check never fired. Caught by the guard tests; switched to an allowlist of the 8 table names plus CTEs. |
| Day 1 | Eval set | First draft graded t02 (top 3 parts by price) as ordered, but 2nd and 3rd place tie on price. Found by checking the gold results for ties; made t02 order-insensitive. |
| Day 1 | Model config | Defaulted to `gemini-2.5-flash` at temperature 0 from training-data memory. Google's docs (checked 1 Dec 2026) limit 2.5 models to keys that used them before and recommend 3.8 Flash / 3.5 Flash-Lite for new projects; for Gemini 3 models they strongly recommend keeping temperature at the default 1.0. Changed the default to `gemini-3.8-flash`, stopped overriding temperature, added `scripts/check_model.py`. |
| Day 1 | `scripts/check_model.py` rewrite | Inlined `genai.Client(...).models.list()`. In google-genai 3.x the client closes its HTTP connection when garbage-collected and the list pages lazily, so it crashed with "client has been closed" on Windows. Kept a reference to the client. Same pattern checked in `agent/llm.py`: there the client lives on the `GeminiLLM` instance, so it is safe. |
| Day 1 | `check_model.py` recommendation | Recommended the first model that answered (3.7 Flash at 57 s/call) instead of the fastest; I overrode it with Flash-Lite (1.4 s). Script now recommends the fastest working model. |
| Day 1 | `ungrounded_numbers` (agent/loop.py) | The answer-grounding check I wrote only compared against final-result cells. On the real baseline it flagged 30 numbers in 14 runs, all false positives. This became the Phase 2 bug; see DEBUG_NOTES.md. |
| Day 1 | `run_eval.py` eval verdict | Appended the eval verdict to each run log without `seq`/`ts`/`t_ms`, so `render_log.py` crashed on every eval-run log. Found when rendering a dry-run log; fixed both sides. |
| Day 1 | `summarize_runs.py` | Stored log paths with Windows backslashes, which did not resolve on Linux. Now written with forward slashes and normalised on read. |
