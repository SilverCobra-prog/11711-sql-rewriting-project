# 11711-sql-rewriting-project

SQL query collections for SQL rewriting experiments live in [benchmarks](benchmarks/).

See [the collection methodology](benchmarks/COLLECTION.md) for sources, pinned
versions, sampling rules, counts, known gaps, and reproduction instructions.
The shared query index is [benchmarks/catalog.jsonl](benchmarks/catalog.jsonl).

Local databases and raw tables live beside each query collection in
`benchmarks/<query-set>/data/`. See [dataset setup and availability](benchmarks/DATA.md)
for sources, sizes, shared links, and remaining gaps. Large data files are ignored
by Git; the download scripts and checksum manifests are tracked.

MusicBrainz uses your [Spring 2026 homework queries](benchmarks/musicbrainz/queries/spring2026/)
and the matching database copied from your Dropbox homework folder.

See [running and benchmarking in DuckDB](benchmarks/BENCHMARKING.md) for native
database preparation, per-dataset commands, and the complete indexed execution
sweep. Its [execution CSV](benchmarks/execution_results.csv) includes original
queries and separately labeled Effi-SQL references, with runtimes and failures.
