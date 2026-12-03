# Phase 2 debug trail

## Baseline (eval `20261201-165532_baseline`)
- Model gemini-3.5-flash-lite, 33 questions, 147 LLM requests, 732 s wall time.
- Accuracy 32/33. Only failure: x02 (customer satisfaction rating, should decline) hit max_steps.
- Median per run: 40.2 s, 4,840 tokens, 3 act steps. Act-step input = 144,594 of 158,209 input tokens (91%).
- Tool calls by the model: describe_table 58, run_sql 35, column_profile 10.

## Bug: the "ungrounded numbers" warning was wrong every time it fired

**Symptom.** The CLI demo printed `Warning: numbers in the answer not found in the result: [5.0]` for
"Which 5 customers have the highest total order value?". The 5 comes from the question. In the
baseline summary, 14 of 30 answered runs carried the same warning (30 flagged numbers), even though
29 of those 30 answers were graded correct.

**What the check was for.** Flag numbers the model states but never retrieved: the cheapest
hallucination signal we have, computed with no extra API calls.

**Hypotheses, each tested against the logs** (classification script run over all 14 flagged runs):

| Hypothesis | Log evidence | Verdict |
|---|---|---|
| Markdown list markers are parsed as numbers | t01/t02 answers are "1. Customer#... 2. ..."; 10 flags are exactly these ordinals | confirmed (10/30) |
| Numbers from the question are restated | s04 flags 45 ("size greater than 45"), j07 flags 1995, j08 flags 20 | confirmed (8/30) |
| ISO dates are split into numbers | d05 answer "1992-01-01 to 1998-08-02" flagged 1992, -1, -1, 1998, -8, -2 | confirmed (6/30) |
| True numbers from an earlier query, not the final one | a03 states order counts 22,682 / 13,564 that appear in an earlier run_sql result; g05 states 85,988 | confirmed (3/30) |
| Numbers derived from the final result | g04 "5 market segments" = row count; j01 "15,000 customers" = sum of the count column | confirmed (3/30) |
| The model actually invented numbers | no flagged number was left unexplained by the five causes above | killed (0/30) |

**Log lines** (all logs are in `logs/samples/`; each `.jsonl` has a rendered `.md` next to it; `seq` is the event number):
- Symptom: `logs/samples/cli/20261201-170815_affe2400.jsonl` seq 15 (`final`): `"ungrounded_numbers": [5.0]` for "Which **5** customers...".
- Ordinals: `logs/samples/20261201-165532_baseline/runs/20261201-170349_t01r0_9fe2555d.jsonl` seq 12: `[5.0, 1.0, 2.0, 3.0, 4.0, 5.0]`, answer is a "1. ... 2. ..." list.
- Question numbers: `logs/samples/20261201-165532_baseline/runs/20261201-165623_s04r0_246e3ba6.jsonl` seq 11: `[45.0]` from "size greater than 45".
- Dates: `logs/samples/20261201-165532_baseline/runs/20261201-170335_d05r0_cd508b8a.jsonl` seq 13: `[2005.0, 1992.0, -1.0, -1.0, 1998.0, -8.0, -2.0]` from "1992-01-01 to 1998-08-02".
- Earlier tool result: `logs/samples/20261201-165532_baseline/runs/20261201-170548_a03r0_afe21682.jsonl` seq 11 flags `[22682.0, 13564.0]`; the same counts are in the run_sql result at seq 8.
- Derived from the result: `logs/samples/20261201-165532_baseline/runs/20261201-165913_j01r0_48f78c8f.jsonl` seq 13: `[15000.0, 5.0]` = column total and row count.

Root cause: the check compared the answer only against the cells of the final result, while a
correct answer legitimately draws on the question, earlier results, and simple aggregates of the
result, and is written in prose with list markers and dates.

**Fix (agent/loop.py `ungrounded_numbers`).** A number is grounded if it matches, at the precision
written, the final result cells, its row count or a column total, a number in the question, or any
tool result row the model saw during the run. List markers are stripped; ISO dates are matched as
whole dates. Regression test for each cause: `tests/test_grounding.py`.

**Verified without spending API quota** (`python eval/replay_grounding.py logs/evals/20261201-165532_baseline`):
- v1 checker: 30 numbers flagged in 14 runs. v2: 0 in 0.
- Recall check: one wrong number planted in each answer (largest figure x 1.07): v2 catches 28/28.

**Fixes considered and rejected**
- *Delete the check.* The planted-number test shows it catches real errors; without it we have no hallucination signal at all.
- *LLM-as-judge.* One extra request per run (~33 per eval against a 500/day quota), nondeterministic, and itself able to hallucinate.
- *Ignore small integers and years.* Hides real errors ("5 customers" when there are 4) and does not explain the 85,988 / 15,000 cases.
- *Prompt the model to only state numbers from the final query.* Changes agent behaviour to suit the checker, makes answers worse (no context like counts), and is unenforceable.

**Trade-off accepted.** A number taken from an earlier query is now "grounded" even though the final
SQL does not reproduce it: the guarantee is "the agent saw it", not "the final query returns it".

## Feature: schema card (all columns in the first prompt)

**Log evidence**
- describe_table is the most-called tool: 58 of 103 model tool calls (56%), i.e. 58 LLM round-trips
  spent reading column names that never change.
- The only failure, x02 (`logs/samples/20261201-165532_baseline/runs/20261201-170628_x02r0_e8279904.jsonl`), spent steps 1-2 and 4-9 (seq 6-22)
  calling describe_table on every table and step 3 (seq 10)
  trying `information_schema.columns` (blocked by the guard), then ran out of steps instead of
  concluding there is no satisfaction column (seq 25: `budget_exceeded`, max_steps).
- x01 also tried `information_schema.columns`: twice, the model asked for the whole schema at once.
- Repeated identical tool calls within a run: 0. That kills the obvious alternative (caching
  describe_table results): there is nothing to cache.
- Each round-trip re-sends the whole history; act steps are 91% of input tokens.

**What it is.** The harness retrieves every table's columns (`schema_overview`, ~350 tokens) and puts
them in the plan prompt. describe_table stays available. `SCHEMA_CARD=0` restores the baseline exactly.

**Alternatives rejected**
- *Allow information_schema in the guard.* The model still has to spend a step to ask, and opening metadata tables widens the guard's surface.
- *Cache describe_table.* Zero repeated calls in the logs, so zero benefit.
- *A larger max_steps.* Treats the symptom; x02 would just explore longer.

**Effect** (eval `20261203-125545_schema-card` vs baseline; same model, same 33 questions, grounding fix does not change agent behaviour):

| metric | baseline | schema card |
|---|---|---|
| accuracy | 32/33 | 33/33 (x02 FAIL -> PASS) |
| describe_table calls (all runs) | 58 | 5 |
| LLM requests per eval | 147 | 109 (-26%) |
| median act steps per run | 3 | 2 |
| max act steps per run | 10 (x02, budget hit) | 6 |
| median tokens per run | 4,840 | 3,898 (-19%) |
| total tokens | 169,319 | 146,409 (-14%) |
| median wall time per run | 40.2 s | 30.0 s |
| ungrounded-number warnings | 30 (all false) | 0 |

Plan-step input tokens rose (13.6k -> 26.4k: the card is in every plan prompt), but act-step input fell
more (144.6k -> 109.7k) because fewer round-trips re-send the history.

**Caveat, honestly.** x02 (`logs/samples/20261203-125545_schema-card/runs/20261203-130353_x02r0_f2be88e8.jsonl`) now declines, but not cleanly: it still tried information_schema once and
re-described the 4 tables it cared about (6 steps of 10) before concluding "no satisfaction column".
The model double-checks the card rather than trusting it. One run per question at temperature 1.0,
so x02's pass is a single sample; the aggregate drop in describe_table calls (58 -> 5) is the robust result.
