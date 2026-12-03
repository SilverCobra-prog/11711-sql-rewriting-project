# Dataset split v4

This version combines every SQLStorm and DuckDB benchmark query from v2's
training, validation, and ID-test partitions into one training pool. It keeps
only the OOD benchmark families in the test split. The v3 split remains frozen.

| Split | Queries |
| --- | ---: |
| Training | 5249 |
| Golden training subset | 869 |
| Silver training subset | 4380 |
| Validation | 0 |
| ID test | 0 |
| OOD test | 571 |

`golden.jsonl` contains training rows with a verified equivalent rewrite that
exceeded 1.1x in both timing rounds. It uses completed v3 training results and
completed validation first-pass measurements. Each row preserves the original SQL and
adds `rewrite_sql` plus timing and review evidence. `silver.jsonl` contains all
remaining training rows; absence of a confirmed rewrite is not proof that a
query is unoptimizable. Golden and silver are disjoint and together cover
`train.jsonl`.

All 5249 SQLStorm/DuckDB source queries are included, including the 16
rows previously excluded from v3 by the pilot prompt budget. The largest full
prompt is 112,579 tokens, below the model's 262,144-token native context.
Some prompts exceed the previous 3,072-token pilot input limit; training runs
must be configured for the actual prompt lengths. `prompt_token_counts.jsonl`
records each training row's size, and `restored_for_context.jsonl` identifies
the 16 restored v3 rows.

The OOD test set has 571 queries from the held-out benchmark families.
The 500+ in-distribution queries formerly in ID test are now training data, so
they are no longer held-out evaluation examples. Use v4 explicitly in training
and evaluation code.
