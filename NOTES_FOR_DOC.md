# Material for the 4-page doc (chosen / rejected / why)

**Agent and outcome.** Text-to-SQL over TPC-H Parquet. Chosen because the outcome is checkable
by execution against gold SQL, it fits e6data's lakehouse/SQL domain, and it fails in natural,
interesting ways (join fan-out, date bounds, ties). Rejected: GitHub release notes (rate limits,
dull failure modes), a web-research agent (no ground truth, results drift between runs).

**Model.** Gemini 3.5 Flash-Lite on the free tier, one of the two models Google recommends for
new projects (Dec 2026). Chosen from a logged probe (scripts/check_model.py, 1 Dec): 3.5/3.6 Flash
returned 503 "high demand", 3.8 Flash timed out (504), 3.7 Flash answered in 57 s, Flash-Lite in
1.4 s with no thinking tokens. Rejected the stronger models because ~6 sequential calls per run made
them unusable; accepted lower accuracy on hard joins, which also gives Phase 2 more to work with.
Rate limit 15 RPM -> LLM_RPM=12 (80%, since the quota is per project, the limiter per process). Temperature left at
Google's default 1.0 (they warn lower values degrade Gemini 3 reasoning), so results vary run to
run: measured with run_eval --repeat instead of hidden behind temperature 0. THINKING_LEVEL is a
cost/quality knob the logs can justify (thinking tokens are reported per call). Rejected: local Ollama (best privacy, but slower and weaker at multi-step tool
use on a laptop; the provider layer makes it a swap later). Note: on the free tier Google may
use prompts to improve its products, which is acceptable only because TPC-H is synthetic.
With real customer data: paid tier or a local model.

**Retrieval design.** Schema is retrieved on demand (describe_table, column_profile), not
dumped into the prompt. Cheaper per question, and the logs show exactly what the model looked
at. Catalog (list_tables) is fetched by the harness up front because every run needs it.
Rejected: full schema in the system prompt (simpler, but hides what the model chose to look at).

**Plan step.** A separate LLM call with tools disabled, so every log has an explicit plan.
Costs one call per run; worth it for debuggability.

**Forced tool calling (mode=ANY).** The model can only finish through final_answer(answer, sql),
so every answer carries a query we can re-run. Rejected: free-text answers (unverifiable).

**Verification.** The harness re-runs the final SQL itself; status is "answered" only if it
runs. Answer numbers are checked against the verified result (ungrounded_numbers).

**Safety: two read-only layers.** (1) sqlglot guard: one SELECT, known tables only, no file
functions. (2) DuckDB: external access off, file reads limited to data/, config locked.
Rejected: keyword regex (false positives on '%delete%' in strings, misses tricks).

**Error handling.** Tools return errors as data; the model sees them and can fix its query.
LLM 429/5xx: retry with backoff, honouring the server's retry delay. Budgets: max steps and
max tokens per run. Every run ends with run_end, even on a crash (finally block).

**Concurrency.** Parallel: eval questions (thread pool). Per run: own DuckDB connection, own
LLM session, own log file. Shared: one rate limiter (quota is per project) and one results
file behind a lock. Must stay sequential: steps within a run (each depends on the last);
a DuckDB connection across threads.

**Privacy.** See README "What the model sees". Logs never hold more than the model saw.

**Tests.** Guard (allowed and rejected SQL), grader (rounding, extra columns, row pairing),
tools (privacy caps, timeout, engine-level block), loop (happy path, decline, bad final SQL,
max steps, crash still closes the log), eval set (gold SQL runs). Plus --dry-run: an oracle
model must score 33/33, which separates harness bugs from agent bugs.

**Grading.** Execution match, not string match: same row count, every gold column matched by
some agent column, rows paired (in order for top-N). Accepts ROUND(x, 2); rejects rounding to integers.

**Coding assistant.** See DEVLOG.md.
