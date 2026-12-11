# 11711-sql-rewriting-project

SQL query collections for SQL rewriting experiments live in [benchmarks](benchmarks/).

For new training and evaluation, use the [deduplicated, context-filtered v3 splits](benchmarks/splits/v3/README.md):
4,176 training, 532 validation, 525 ID test and 571 OOD test queries. SQLStorm and
DuckDB query families are unique and checked against the other benchmark datasets.
Training and validation fit the configured SQL-only GRPO prompt budget; test sets
are preserved from v2.

See [the collection methodology](benchmarks/COLLECTION.md) for sources, pinned
versions, sampling rules, counts, known gaps, and reproduction instructions.
The active query index is [benchmarks/catalog.jsonl](benchmarks/catalog.jsonl):
6,069 entries, including DSB's 37 templates, plus 300 separate Effi-SQL references.

Local databases and raw tables live beside each query collection in
`benchmarks/<query-set>/data/`. See [dataset setup and availability](benchmarks/DATA.md)
for sources, sizes, shared links, and remaining gaps. Large data files are ignored
by Git; the download scripts and checksum manifests are tracked.

Collaborators granted AWS access can download the shared database snapshot from
the private S3 bucket using [the S3 data access guide](benchmarks/S3_DATA_ACCESS.md).
It includes the bucket link, download command, and checksum verification steps.

MusicBrainz is excluded from the active set. Its 13 Spring 2026 homework files and
matching local data are retained, with entries in
[the excluded catalog](benchmarks/catalog.excluded.jsonl). Query indices stay
stable, so historical CSVs remain comparable.

See [running and benchmarking in DuckDB](benchmarks/BENCHMARKING.md) for native
database preparation, per-dataset commands, and the complete indexed execution
sweep. Its [execution CSV](benchmarks/execution_results.csv) includes original
queries and separately labeled Effi-SQL references, with runtimes and failures.
The [409-case error retest](benchmarks/error_retest_409.csv) records updated
outcomes separately; unfinished cases are explicitly marked `pending`.
The current [profiled run](benchmarks/execution_profiled_fair.csv) adds CPU utilization,
memory, disk I/O, and timing measurements. It is complete: 6,029 succeeded and
340 errored. Queries 1683 and 3571 are retained in the audit CSV as `too_long`
and removed from the active set via [query exclusions](benchmarks/query_exclusions.json).
Existing outcomes from the [earlier run](benchmarks/execution_profiled_1h.csv) are
preserved. Full profiles, plans, logs, and resource time series are stored locally
under `benchmarks/results/full-profile-fair/` and the original profile directory;
see [the diagnostics guide](benchmarks/BENCHMARKING.md).

The [SQL-only rewrite experiment](benchmarks/BLIND_REWRITE_PASS.md) pins
**Ministral 3 14B on AWS Bedrock**, with no schema, plans, statistics or runtime
feedback in the prompt. Its inputs and resumable generation/benchmark code are
ready; inference is currently blocked by AWS account verification. See the
[status receipt](benchmarks/ministral_14b_blind_pass1.status.json). No rewrite
timings or correctness claims have been produced while that blocker remains.
