# Eval summary: 20261201-165532_baseline

Model `gemini-3.5-flash-lite`, config `7331aa3321`, 33 runs.

## Accuracy: 32/33 (97%)

| category | correct | total |
|---|---|---|
| ambiguous | 3 | 3 |
| dates | 5 | 5 |
| decline | 2 | 3 |
| group_by | 5 | 5 |
| join | 5 | 5 |
| join_fanout | 3 | 3 |
| simple | 6 | 6 |
| top_n | 3 | 3 |

## Failures (1)

| id | status | reason | log |
|---|---|---|---|
| x02 | max_steps | status=max_steps (expected declined) | `logs/samples/20261201-165532_baseline/runs/20261201-170628_x02r0_e8279904.jsonl` |

## Cost

- Wall time per run: median 40.2s, max 75.0s
- Tokens per run: median 4,840, max 18,381, total 169,319
- Act steps per run: median 3, max 10
- LLM retries (rate limits etc.): 0
- LLM requests against the daily quota: 147 (calls + retries)

| tokens by step type | input | output | thinking |
|---|---|---|---|
| plan | 13,615 | 4,156 | 0 |
| act | 144,594 | 6,954 | 0 |

## Tools

| tool | calls | errors | error rate |
|---|---|---|---|
| describe_table | 58 | 0 | 0% |
| run_sql | 35 | 2 | 6% |
| column_profile | 10 | 0 | 0% |

Top tool errors:

- (2x) `Rejected by SQL guard: Unknown table '…'. Tables: region, nation, customer, supplier, part, partsupp, orders, `

## Repeated identical tool calls within a run (0 runs)

- none

## Budget hits: ['x02']

## Answers with numbers not found in the verified result (14)

- s04: [45.0]
- g04: [5.0]
- g05: [85988.0]
- j01: [15000.0, 5.0]
- j04: [23.0]
- j07: [1995.0]
- j08: [20.0]
- d01: [1996.0]
- d02: [1997.0]
- d05: [2005.0, 1992.0, -1.0, -1.0, 1998.0, -8.0, -2.0]
- t01: [5.0, 1.0, 2.0, 3.0, 4.0, 5.0]
- t02: [3.0, 1.0, 2.0, 3.0]
- t03: [3.0]
- a03: [22682.0, 13564.0]