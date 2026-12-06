**Golden membership override:** query indices 3283 and 3714, promoted by commit `87733656e8fb6b105aa65babcb2b67a8aa1d00b3`, are returned to silver at the user’s request. The third promotion, 3719, is already held out in validation. Historical rewrite evidence below is retained; golden membership is defined by `golden.jsonl`.

# Dataset split v7

v7 is v6 with a held-out **validation set**: 100 golden queries drawn at random (seed 11711, prompts up to 3500 tokens) moved from training to `validation.jsonl`. 113 further training rows (78 golden, 35 silver) whose SQL or golden rewrite is a near copy of a validation query or its rewrite (token-trigram Jaccard >= 0.7 after normalization) are removed from training and listed in `removed_for_validation_overlap.jsonl`. Use validation to choose models, checkpoints and settings; **never train on `validation.jsonl`, `test.jsonl` or `ood_test.jsonl`**. Train only on this split's `train.jsonl`, `golden.jsonl` and `silver.jsonl`: v6's golden set and the `golden_additions_*` evidence logs still contain the validation queries. `scripts/check_test_contamination.py --split v7` checks training against both the test set and validation.

**Test set: Effi-SQL removed.** The 300 Effi-SQL queries are SFT training data for the Ministral models (`benchmarks/MINISTRAL_SFT.md`), so v7's `test.jsonl` / `ood_test.jsonl` keep only the other 271 OOD queries (JOB, TPC-DS, DSB, TPC-H); `removed_from_test.jsonl` lists the removed ones. Results on v7's test set are not comparable with results on the 571-query test set of v4-v6; v6 keeps it. v6 remains frozen. Use v7 explicitly in training and evaluation code.

The v6 description follows.

v6 is v5 without 13 training rows that duplicate a test query under another spelling or are close variants of one (2 golden, 11 silver). DuckDB's imdb benchmark copies JOB 15a-15d with one alias renamed, and nine SQLStorm/DuckDB rows are variants of TPC-H Q1; the family fingerprint keeps alias names, so it missed them. Each is listed with its matching test query in `removed_for_test_contamination.jsonl`. `scripts/check_test_contamination.py --split v6` compares every training query and golden rewrite with the test set after normalizing aliases, quoting, case and literals, and by token-trigram similarity, and finds no match. The OOD test set and all other files are unchanged from v5; v5 remains frozen. Use v6 explicitly in training and evaluation code.

The v5 description follows.

v5 is v4 with silver training rows promoted to golden by manual rewrite passes (see `benchmarks/MANUAL_PASSES.md` and the additions listed at the end). Every other file is identical to v4, including train, OOD test and execution tasks. v4 remains frozen; use v5 explicitly in training and evaluation code.

The rest of this README is carried over from v4.

v4 combines every SQLStorm and DuckDB benchmark query from v2's
training, validation, and ID-test partitions into one training pool. It keeps
only the OOD benchmark families in the test split. The v3 split remains frozen.

| Split | Queries |
| --- | ---: |
| Training | 5023 |
| Golden training subset | 775 |
| Silver training subset | 4248 |
| Validation | 100 |
| ID test | 0 |
| OOD test | 271 |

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

In v4-v6 the OOD test set has 571 queries from the held-out benchmark families (v7: 271, without Effi-SQL).
The 500+ in-distribution queries formerly in ID test are now training data, so
they are no longer held-out evaluation examples. In v7, use v7 explicitly in training
and evaluation code.

<!-- golden additions -->
## Golden additions after the initial build

- `claude-code-manual-2026-12-05`: 16 silver rows promoted to golden (query_index 350, 2647, 2727, 2762, 2764, 2772, 2790, 3142, 3243, 3245, 3352, 3568, 3572, 3641, 3671, 3741). Rewrites were written by hand and checked with the same rule: exact result equivalence on the benchmark fixture and paired speedups above 1.1x in two independent timing rounds, at most three tries per query. Every attempt, including failed ones, is in `golden_additions_claude-code-manual-2026-12-05.jsonl`.

- `claude-code-manual-2026-12-05-overnight`: 50 silver rows promoted to golden (query_index 197, 204, 268, 287, 328, 1915, 2248, 2282, 2593, 2618, 2648, 2696, 2711, 2725, 2782, 2802, 2812, 2842, 2861, 2870, 2873, 2876, 2886, 2911, 2916, 2923, 2926, 2936, 2989, 3010, 3080, 3143, 3205, 3216, 3272, 3361, 3380, 3398, 3539, 3562, 3609, 3630, 3638, 3662, 3669, 4763, 4950, 4993, 5174, 5319). Rewrites were written by hand and checked with the same rule: exact result equivalence on the benchmark fixture and paired speedups above 1.1x in two independent timing rounds, at most three tries per query. Every attempt, including failed ones, is in `golden_additions_claude-code-manual-2026-12-05-overnight.jsonl`.

- `claude-code-manual-2026-12-05-batch3`: 19 silver rows promoted to golden (query_index 2545, 2803, 2813, 2929, 3740, 4780, 6402, 6404, 6410, 6450, 6457, 6489, 6511, 6518, 6522, 6523, 6533, 6544, 6567). Rewrites were written by hand and checked with the same rule: exact result equivalence on the benchmark fixture and paired speedups above 1.1x in two independent timing rounds, at most three tries per query. Every attempt, including failed ones, is in `golden_additions_claude-code-manual-2026-12-05-batch3.jsonl`.

- `claude-code-manual-2026-12-05-slow-over-5s`: 3 silver rows promoted to golden (query_index 3283, 3714, 3719). Rewrites were written by hand and checked with the same rule: exact result equivalence on the benchmark fixture and paired speedups above 1.1x in two independent timing rounds, at most three tries per query. Every attempt, including failed ones, is in `golden_additions_claude-code-manual-2026-12-05-slow-over-5s.jsonl`.
