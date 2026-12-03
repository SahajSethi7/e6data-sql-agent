# Eval summary: 20261203-125545_schema-card

Model `gemini-3.5-flash-lite`, config `3477f0e09a`, 33 runs.

## Accuracy: 33/33 (100%)

| category | correct | total |
|---|---|---|
| ambiguous | 3 | 3 |
| dates | 5 | 5 |
| decline | 3 | 3 |
| group_by | 5 | 5 |
| join | 5 | 5 |
| join_fanout | 3 | 3 |
| simple | 6 | 6 |
| top_n | 3 | 3 |

## Failures (0)

| id | status | reason | log |
|---|---|---|---|

## Cost

- Wall time per run: median 30.0s, max 55.0s
- Tokens per run: median 3,898, max 13,841, total 146,409
- Act steps per run: median 2, max 6
- LLM retries (rate limits etc.): 1
- LLM requests against the daily quota: 109 (calls + retries)

| tokens by step type | input | output | thinking |
|---|---|---|---|
| plan | 26,419 | 4,521 | 0 |
| act | 109,671 | 5,798 | 0 |

## Tools

| tool | calls | errors | error rate |
|---|---|---|---|
| run_sql | 33 | 1 | 3% |
| describe_table | 5 | 0 | 0% |
| column_profile | 4 | 0 | 0% |

Top tool errors:

- (1x) `Rejected by SQL guard: Unknown table '…'. Tables: region, nation, customer, supplier, part, partsupp, orders, `

## Repeated identical tool calls within a run (0 runs)

- none

## Budget hits: none

## Answers with numbers not found in the verified result (0)

- none

## Versus baseline `20261201-165532_baseline`: 32/33 -> 33/33

| id | before | after |
|---|---|---|
| x02 | FAIL | PASS |