# Recommended dataset split — frozen version 1

| Dataset | Training | Validation | ID Test | OOD Test |
| --- | ---: | ---: | ---: | ---: |
| TPC-H | 0 | 0 | 0 | 22 |
| TPC-DS | 0 | 0 | 0 | 99 |
| SQLStorm | 4,000 | 500 | 500 | 0 |
| DSB | 0 | 0 | 0 | 37 templates |
| IMDB (JOB) | 0 | 0 | 0 | 113 |
| DuckDB Benchmarks | 400 | 50 | 50 | 0 |
| Effi-SQL | 0 | 0 | 0 | 300 |
| **Total** | **4,400** | **550** | **550** | **571** |

There are **6,071 original queries/templates** and **1,121 held-out test cases**.
Effi-SQL has 300 original problems; its optimized references remain paired with
those OOD problems as metadata, not 300 extra test cases or prompt demonstrations.
DSB's 37 templates use the existing SF1/seed997 concrete SQL for execution; future
instances of a template inherit its OOD membership. MusicBrainz stays excluded.

## Files and use

- `train.jsonl`, `validation.jsonl`, `id_test.jsonl`, `ood_test.jsonl`: the four
  disjoint partitions, including stable IDs, SQL, source/provenance and hashes.
- `test.jsonl`: ID Test plus OOD Test, retaining the individual split label.
- `*.indices.json`: corresponding stable query-index arrays.
- `execution_tasks.jsonl`: portable fixture/database execution metadata by index.
  Database paths are relative to `benchmarks/`; SQL comes from the partition row.
- `summary.json`: exact counts, source hashes, seed, supplemental cases and
  manifest checksums.
- `replaced_for_overlap.jsonl`: earlier DuckDB cases replaced to keep query
  families out of both training and OOD testing.
- `sources/` and `source_trees/`: pinned supplemental SQL and SQLStorm source
  listings used to reach the requested counts without restoring excluded cases.

Training is for model updates; validation is for hyperparameters/checkpoint
selection. Freeze both test sets before training and report ID and OOD metrics
separately. Test outputs must not be used for training or prompt tuning. The
first-pass benchmark uses one zero-shot Qwen rewrite per test input, followed by
DuckDB timing and exact output checking; no test-feedback rewrite loop is used.

## Reproducibility and grouping

The seed is `sql-rewriting-split-v1-2026-11-21`. Assignment uses deterministic
SHA-256 ordering and exact-size subset selection over whole query families.
Family fingerprints remove SQL comments/whitespace, fold unquoted identifiers
to lowercase, and normalize numeric/string literals. This keeps literal-only,
comment and formatting variants together. Quoted identifiers are preserved.
ID test families are allocated first, then validation, then the remaining
families form training. No family fingerprint crosses partitions.

The splitter does not select by measured speed, model output, correctness,
successful execution or rewards. Syntactically problematic upstream cases remain
eligible and will receive explicit benchmark failure labels. Grouping is a
conservative lexical safeguard; it does not prove that all semantically related
queries have been identified.

## Source membership adjustments

The active historical corpus had 4,998 SQLStorm queries because indices 1683 and
3571 were excluded as too long. Two different queries were fetched from the same
pinned SQLStorm revision to restore 5,000, maintaining 1,250 per source schema.
The two excluded queries remain excluded.

Of the earlier 500 DuckDB cases, 196 shared a normalized family with a fixed
OOD benchmark. They were replaced with other eligible cached upstream DuckDB
workloads. Thus the new split contains 500 DuckDB cases without placing those
held-out families in training or ID evaluation. Supplemental source files and
IDs are recorded, rather than duplicating rows to manufacture the target counts.
New IDs 6385–6582 belong to this split version; the active historical catalog,
existing benchmark indices, running experiment manifests and results are intact.

OOD here evaluates a change of benchmark source. SQLStorm includes TPC-H,
TPC-DS and JOB schemas, so schema overlap remains between training and OOD sets.
Report this as **source-level OOD**; unseen-schema generalization needs an
additional schema-isolated experiment with a different selection policy.

All manifests contain original source SQL or the same generated/compatibility-
adjusted SQL used for model input in the earlier experiment. No generated LLM
rewrite is a training input or label in these files. Prior zero-shot generation
did not update model weights. No optimizer training has been performed.

## Regenerate and validate

```sh
uv run scripts/create_dataset_splits.py --fetch-replacements
# Once supplemental sources are cached, offline reproduction works:
uv run scripts/create_dataset_splits.py
uv run --with duckdb==1.4.3 python -m unittest discover -s scripts -p 'test_dataset_splits.py'
```

Source revisions come from `benchmarks/sources.lock.json`. New SQLStorm files
are verified against their upstream Git blob SHA-1 and stored with SHA-256.
DuckDB run blocks are extracted from pinned local benchmark definitions; their
source URLs refer to those complete definitions. Manifest `source_sha256` hashes
the local SQL file, while `input_sha256` hashes the exact model-input SQL.
