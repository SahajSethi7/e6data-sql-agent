# SQL analyst agent (TPC-H on Parquet)

**Outcome:** given a plain-English question about the TPC-H dataset stored as Parquet files,
return the answer and the single read-only SQL query that produced it. The harness re-runs
that query itself, so every answer ships with a result you can reproduce.

## Run it in three commands

Prerequisites: Python 3.10+, [uv](https://docs.astral.sh/uv/) (`pip install uv`), and a free
Gemini API key from [AI Studio](https://aistudio.google.com/apikey) in a `.env` file
(`copy .env.example .env` on Windows, `cp .env.example .env` elsewhere, then paste the key).

```bash
uv sync                                    # install dependencies
uv run python scripts/make_data.py         # generate TPC-H SF0.1 as Parquet (~35 MB, ~10 s)
uv run python -m agent "Which 5 customers have the highest total order value?"
```

Each run prints the answer, the SQL, the verified result, time and tokens, and the path of
its log. Make a log readable with `uv run python scripts/render_log.py <log.jsonl>`.

## Evaluate

```bash
uv run python eval/run_eval.py --label baseline          # 33 questions, graded against gold SQL
uv run python eval/summarize_runs.py logs/evals/<id>     # failures, cost, tool errors, repeats
uv run python eval/summarize_runs.py logs/evals/<new> --baseline logs/evals/<old>   # before/after
uv run python eval/run_eval.py --dry-run                 # harness self-test, no API key needed
uv run pytest                                            # unit tests (guard, tools, loop, grader)
```

## Phase 2: what the logs showed and what changed

Full trail with log-line references: [`DEBUG_NOTES.md`](DEBUG_NOTES.md). Logs of both evals and the CLI
demo run are committed in [`logs/samples/`](logs/samples/) (`.md` files are readable renders).

- **Bug fixed:** the "numbers not found in the result" warning fired on 14 of 30 answered runs, and all
  30 flagged numbers were false alarms (list markers, numbers from the question, date pieces, earlier
  results, totals). Reproduce before/after with no API calls:
  `uv run python eval/replay_grounding.py logs/samples/20261201-165532_baseline` -> 30 false flags to 0,
  and 28/28 planted wrong numbers still caught.
- **Feature added:** schema card. 56% of the model's tool calls were `describe_table`; the full schema
  now goes into the first prompt. `SCHEMA_CARD=0` restores the baseline. Result on the same 33 questions:
  32/33 -> 33/33, describe_table 58 -> 5, requests 147 -> 109, median tokens/run 4,840 -> 3,898.
  `uv run python eval/summarize_runs.py logs/samples/20261203-125545_schema-card --baseline logs/samples/20261201-165532_baseline`

## Other scripts

| Command | What it does |
|---|---|
| `uv run python scripts/check_model.py` | which Gemini models your key can use and how fast they answer right now |
| `uv run python scripts/render_log.py <log.jsonl>` | readable Markdown timeline of one run |
| `uv run python scripts/export_samples.py --evals <id>` | copy an eval's logs into the committed `logs/samples/` |

## How it works

```
question -> schema card (harness) -> plan (LLM, tools off) -> tool loop (LLM, tools forced)
         -> final_answer(answer, sql) -> harness re-runs sql -> answer + sql + verified result
```

| Piece | File | Notes |
|---|---|---|
| Agent loop | `agent/loop.py` | step and token budgets; never dies on a tool error |
| Tools | `agent/tools.py` | `list_tables`, `describe_table`, `column_profile`, `run_sql`, `final_answer` |
| SQL guard | `agent/guard.py` | sqlglot parse: one SELECT, known tables only, no file functions |
| DuckDB sandbox | `agent/tools.py` | external access off, reads limited to `data/`, config locked |
| LLM | `agent/llm.py` | Gemini via `google-genai`; shared rate limiter; retry with backoff |
| Logs | `agent/logger.py` | one JSONL per run: input, plan, every LLM and tool call, final, totals |
| Eval | `eval/` | 33 questions in 8 categories, execution-based grading |

## What the model sees, what the logs keep

- **Model sees:** table and column names, row counts, value lists only for text columns with
  25 or fewer distinct values, and at most 20 rows per query, with long text clipped.
- **Logs keep:** the same capped results the model saw, plus SQL, timings and tokens. No API
  keys, no absolute paths. The eval grader reads full results locally but never logs them.
- **Never leaves the machine:** the Parquet files and anything beyond those 20 rows per query.
