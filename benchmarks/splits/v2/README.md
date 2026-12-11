# Deduplicated dataset split — version 2

Use this version for new training and evaluation datasets. It derives from frozen
v1 without reassigning queries, changing SQL, or selecting by execution results.

| Dataset | Training before → after | Validation before → after | ID test before → after |
| --- | ---: | ---: | ---: |
| SQLStorm | 4,000 → 3,847 | 500 → 489 | 500 → 482 |
| DuckDB Benchmarks | 400 → 343 | 50 → 45 | 50 → 43 |
| **Total** | **4,400 → 4,190** | **550 → 534** | **550 → 525** |

Removed **251 rows (4.6%)** from the 5,500 SQLStorm/DuckDB rows. OOD stays at
571 queries. The full corpus shrinks from **6,071 to 5,820**; combined ID/OOD test
shrinks from **1,121 to 1,096**.

Deduplication retains the lowest stable query index per existing v1 query family.
Families ignore comments, whitespace, unquoted identifier case and numeric/string
literal values. Literal-only variants therefore count as duplicates. This is a
lexical comparison, not a proof of semantic equivalence. No family occurs twice
among the retained SQLStorm/DuckDB rows or crosses partitions.

SQLStorm/DuckDB families are also checked against **TPC-H, TPC-DS, JOB, DSB,
Effi-SQL and excluded MusicBrainz**. The comparison includes catalog source SQL,
Effi-SQL reference solutions, and the concrete/compatibility-adjusted OOD inputs.
Any overlapping SQLStorm/DuckDB row is removed, while the other dataset is kept.
This broader check found **zero additional overlaps** in v1; v1 had already
replaced 196 DuckDB queries overlapping OOD families. See
[v1 provenance](../v1/README.md) for that earlier adjustment.

`train.jsonl`, `validation.jsonl`, `id_test.jsonl`, `ood_test.jsonl`, `test.jsonl`
and their index arrays follow the v1 format. `execution_tasks.jsonl` contains only
retained indices. Source paths intentionally refer to existing benchmark files,
including supplemental sources under `splits/v1/sources/`; retain that directory.

`removed_duplicates.jsonl` records each removal and its retained representative
or other-dataset matches. `other_dataset_families.jsonl` records every comparison
input's provenance and fingerprint. `summary.json` records counts and checksums.

Reproduce and verify offline, with no third-party dependencies:

```sh
python3 scripts/deduplicate_dataset_splits.py
python3 -m unittest discover -s scripts -p 'test_deduplicate_dataset_splits.py'
```

Historical experiment runners and frozen prompt manifests still default to v1;
their counts and results remain tied to that population. New consumers should
read v2 explicitly and use `summary.json` for counts. Runners with hardcoded v1
counts require adaptation before evaluating v2. Existing benchmark results have
not been recomputed.

## Token limit audit

All 5,820 queries were counted with the pinned Qwen3.5-9B tokenizer, with
truncation disabled. **None exceeds 262,144 SQL tokens**, so this cutoff removes
zero rows. The largest query, index 409 (`recursive_cte/flummi_ray`), has
112,437 tokens. See `token_length_audit.json` for every query's count, tokenizer
provenance and audited manifest hashes. Counts cover SQL only; prompt instructions
and generated output require additional context space.
