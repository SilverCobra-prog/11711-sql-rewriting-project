# Benchmark collection methodology

Collected on November 18, 2026 for this SQL rewriting project.

This document describes the query-source collection. The current catalog has
**6,069 active entries**, including all 37 DSB templates. MusicBrainz's 13 entries
are excluded from the active set and retained in [catalog.excluded.jsonl](catalog.excluded.jsonl).
Stable execution indices are assigned before exclusion. Populated datasets have since been added under each query set’s
`data/` directory; see [DATA.md](DATA.md) for database sources, sizes, verification,
and remaining gaps. Query execution results are not part of this collection.

## What was collected

| Dataset | Catalog entries | What the count means |
| --- | ---: | --- |
| TPC-H | 22 | DuckDB's fixed-parameter query files |
| TPC-DS | 99 | DuckDB's numbered query files; a file can contain multiple statements |
| SQLStorm | 4,998 | Initial deterministic 5,000-case subset, excluding two queries marked `too_long` |
| DSB | 37 | PostgreSQL query templates requiring parameter generation |
| IMDB / JOB | 113 | Original JOB query files from a distribution mirror |
| MusicBrainz (excluded) | 13 archived | Your Spring 2026 submission, retained for historical provenance |
| DuckDB benchmarks | 500 | Extracted timed SQL workloads from benchmark definitions |
| Effi-SQL | 300 | Original queries, each accompanied by an optimized reference |

Effi-SQL's 300 optimized reference queries are separate from the 300 catalog
entries. The repository also retains 1,283 DuckDB benchmark definitions and their
downloaded SQL/template/documentation support files; these are not 1,283 extra
evaluation entries.

**The archived MusicBrainz collection uses your own Spring 2026 homework queries**, imported from
`~/Dropbox/15445/placeholder`. The original 20 third-party SQL files remain archived
under `upstream/` for provenance but are excluded from the active catalog. The
original approximate target of 30 queries was superseded by your instruction to
use this submission.

## Sources and versions

GitHub sources were discovered through web search and inspected through GitHub's
repository/tree APIs. When API rate limits interrupted discovery, shallow Git
clones without checked-out files were used to inspect candidate repositories.
SQL files from unrelated assignments, including IMDb and Olympics homework, were
not included in MusicBrainz. Downloads use raw file URLs at fixed revisions.

| Collection | Source | Pinned revision |
| --- | --- | --- |
| TPC-H, TPC-DS, DuckDB | [duckdb/duckdb](https://github.com/duckdb/duckdb) | `aa87a115e8ad8affc3a4ee2e373525cbb2c6efd8` |
| SQLStorm | [SQL-Storm/SQLStorm](https://github.com/SQL-Storm/SQLStorm) | `b3bb0b96794a6afe9bb8f3ff2b243562b779c40d` |
| DSB | [microsoft/dsb](https://github.com/microsoft/dsb) | `ec9a156ceee923db1114cbe388f6183b53d49787` |
| JOB | [gregrahn/join-order-benchmark](https://github.com/gregrahn/join-order-benchmark) | `a39603662e023e449cb2121997a5034df9e02ebf` |
| Effi-SQL | [birdsql/Effi-SQL](https://huggingface.co/datasets/birdsql/Effi-SQL) | `86cbcc9efbd31db32a46897d47cbf865b1cba3a4` |
| Archived MusicBrainz, Fall 2020 | [ysj1173886760/Learning](https://github.com/ysj1173886760/Learning) | `55ab2a3664bfa0f69ebe677123f4ff6795a1343f` |
| Archived MusicBrainz, Fall 2023 | [SilentThink/CMU15445_Homework](https://github.com/SilentThink/CMU15445_Homework) | `0518c778951febea82f3f509712d1b592ccba54b` |

JOB's source is a distribution mirror, whose README states that it is not
maintained by the benchmark's original authors. TPC-H and TPC-DS come from
DuckDB's adaptations rather than directly from TPC's distribution tools.

The active MusicBrainz files are local user-owned sources rather than a public Git
revision. Their individual SHA-256 checksums and original paths are recorded in
`sources.lock.json`. The matching assignment is
[Spring 2026](https://15445.courses.cs.cmu.edu/spring2026/homework1/).

The archived MusicBrainz assignment snapshots come from
[Fall 2020](https://15445.courses.cs.cmu.edu/fall2020/homework1/),
[Fall 2023](https://15445.courses.cs.cmu.edu/fall2023/homework1/), and
[Spring 2024](https://15445.courses.cs.cmu.edu/spring2024/homework1/).
These HTML pages have a collection date and content checksum rather than a Git
revision. If the live pages change, the downloader rejects the changed content
against the recorded checksum.

## Selection and extraction rules

### TPC-H and TPC-DS

All `.sql` files were downloaded from these DuckDB source directories:

- `extension/tpch/dbgen/queries/`: `q01.sql` through `q22.sql`.
- `extension/tpcds/dsdgen/queries/`: `01.sql` through `99.sql`.

The files retain DuckDB's existing parameter choices and SQL syntax. No query
generator was run and no scale factor was selected during collection. File
counts should not be interpreted as the number of statements after splitting SQL.

### SQLStorm

Only the published `v1.0/<schema>/queries/*.sql` files were eligible. Intermediate
`queries_generated` files, old v0.0 queries, and Snowflake-specific variants were
excluded. GitHub's recursive trees for the entire repository and v1.0 directory
were truncated, so complete listings were fetched separately for each schema's
`queries` directory before sampling.

| Schema | Available query files | Selected |
| --- | ---: | ---: |
| TPC-H | 17,036 | 1,250 |
| TPC-DS | 15,242 | 1,250 |
| JOB | 11,714 | 1,250 |
| StackOverflow | 18,251 | 1,250 |

For each schema, the full repository-relative path, such as
`v1.0/tpch/queries/<filename>.sql`, was encoded as UTF-8 and hashed with SHA-256.
Paths were sorted by their hexadecimal digest and the first 1,250 were selected.
The selected paths are explicitly recorded in `sources.lock.json`.

This is a reproducible, balanced sample by schema. It is not stratified by query
complexity, and collection did not filter queries by local parse or execution
success. Duplicate query text was retained.

### DSB

The 37 main PostgreSQL templates were collected from:

- `query_templates_pg/agg_queries/query*.tpl`: 15 templates.
- `query_templates_pg/multi_block_queries/query*.tpl`: 22 templates.

The upstream PostgreSQL directory, including the 15 derived SPJ templates and
dialect support files, was preserved. The SPJ templates are support material and
are excluded from the main count of 37. Upstream workload-generation scripts and
configuration examples were also downloaded.

The main templates retain their `define` statements and substitution markers.
They are cataloged as `kind: template`, with
`requires_parameter_generation: true`. No parameter values were invented or
substituted; these files need the upstream generator before execution.

### IMDB / JOB

The 113 root-level filenames matching `\d+[a-z]\.sql` were selected. The upstream
README, schema, and foreign-key index script were preserved separately. The
subsequent IMDb data download is documented in [DATA.md](DATA.md).

### MusicBrainz

Your 13 `.sql` files were copied byte-for-byte from
`~/Dropbox/15445/placeholder` to `musicbrainz/queries/spring2026/`. This set covers
10 questions: Q2, Q3, and Q4 each have SQLite and DuckDB variants. Q1 uses SQLite;
Q5 through Q10 use DuckDB. No SQL was rewritten or synthesized.

The active catalog uses `authority: user_submission`, labels each file with its
actual dialect, and points to `musicbrainz/data/musicbrainz-cmudb2026.db`. The
matching 865,153,024-byte database was copied from the same homework folder and
passed SQLite `PRAGMA quick_check`. The sample Q1 query also ran successfully.
Individual benchmark queries are still marked `not_executed` in the catalog; this
collection does not claim full result validation.

The original Fall 2020 and Fall 2023 third-party files remain recorded as
`archived_query` sources and are omitted from the active catalog. They are not
combined with the Spring 2026 database.

### DuckDB benchmarks

All 1,283 upstream `.benchmark` definitions were downloaded, along with benchmark
`.benchmark.in`, `.sql`, `.md`, and named license files. The later data preparation
also retrieved the packaged `benchmark/` and `data/` trees, including fixture and
answer files, under `duckdb/data/upstream/`. See [DATA.md](DATA.md) for external
datasets and reduced local samples. A benchmark runner has not been built here.

The indexer extracts the timed `run` workload rather than setup SQL:

1. Resolve `template <path>` declarations using literal `${NAME}` substitutions
   from the definition's `NAME=value` assignments.
2. For an inline `run` block, collect SQL until the next blank line. For
   `run <path>`, read the referenced downloaded SQL file, including TPC-H/TPC-DS
   source files where applicable.
3. Exclude unresolved variables, missing run files, empty blocks, and workloads
   whose first non-comment token is outside `SELECT`, `WITH`, `FROM`, `SUMMARIZE`,
   `EXPLAIN`, or `PIVOT`.
4. Rank eligible definitions by SHA-256 of their original repository-relative
   path and retain the first 500.

At the pinned revision, 1,046 definitions passed this extraction/filtering step;
148 were classified as non-read-query workloads and 89 had unresolved variables.
The precise exclusions are recorded in `summary.json`. The initial-token filter
is a collection heuristic, not a SQL parser or a guarantee that a workload is
read-only or independently executable.

Selected workloads include TPC-H, TPC-DS, and IMDb cases already represented in
other datasets. They also include microbenchmarks, recursive CTEs, ClickBench,
Advent of Code, and other benchmark families. No cross-dataset deduplication was
performed. Every selected entry has `requires_benchmark_setup: true` and links
back to its original definition for setup requirements.

### Effi-SQL

The pinned Hugging Face file `effi-sql-pg.jsonl` was downloaded in full and parsed
as JSON Lines. All 300 records were retained:

- `base_sql` becomes `effi_sql/queries/<id>.sql`.
- `optimized_sql` becomes `effi_sql/references/<id>.sql`.
- The original JSONL retains plans, timings, database names, and other metadata.

The 300 cases cover `tpch` (238), `solar_panel` (26),
`robot_fault_prediction` (22), and `polar_equipment` (14). Reference SQL remains
separate from the original query input to support rewrite evaluation without
automatically feeding the reference into an optimizer.

## Preservation and generated files

The downloader writes upstream files as their original bytes. It does not
reformat, translate, repair, or execute them. Derived DuckDB and Effi-SQL SQL files
are decoded text with trailing whitespace removed at the end of the file and one
final newline; SQL content is otherwise retained.

| File or directory | Purpose |
| --- | --- |
| `sources.lock.json` | Source revisions, exact URLs, local paths, byte sizes, and SHA-256 checksums for 7,110 downloaded or locally imported files |
| `catalog.jsonl` | One record per evaluation query file, Effi-SQL case, or main DSB template |
| `summary.json` | Dataset counts, exact-text uniqueness count, and DuckDB extraction exclusions |
| `<dataset>/upstream/` | Supporting upstream material and archived third-party MusicBrainz SQL |
| `sqlstorm/v1.0/` | Selected SQLStorm query files with upstream schema paths preserved |
| `<dataset>/queries/` | Direct query files or extracted SQL, where applicable |
| `effi_sql/references/` | Optimized reference queries |
| `musicbrainz/assignments/` | Official course-page HTML snapshots |

Catalog paths are relative to `benchmarks/`. Each entry includes an identifier,
dataset, schema label, dialect label, source URL, source-file path, SQL checksum,
and validation status. Dialect labels describe provenance rather than verified
compatibility; in particular, `multi_engine` does not certify that every SQLStorm
query runs on every engine.

Upstream license files and notices were retained where found. DuckDB, SQLStorm,
and DSB have repository-level licenses, but TPC-derived material also carries
TPC-specific terms; the TPC-H generator's supplied license is preserved. Effi-SQL's
dataset card declares Apache-2.0. No root-level license was identified for the JOB
mirror or either selected MusicBrainz solution source. Attribution here does not
assign a new license to third-party material or settle redistribution permissions.

## Reproduction and checks performed

From the repository root, using Python 3 and its standard library:

```sh
# Download the exact locked files; requires network access.
python3 scripts/fetch_benchmarks.py

# Verify downloaded source bytes offline.
python3 scripts/fetch_benchmarks.py --verify

# Rebuild extracted SQL, the catalog, and summary offline.
python3 scripts/index_benchmarks.py
```

The downloader uses up to 16 concurrent requests, a 90-second request timeout,
and up to five attempts for network/HTTP failures. Existing files matching their
recorded checksum are reused. Re-downloads must match the lock's checksum;
completed downloads have their metadata saved even if another file fails.

The lock is the complete download inventory. Initial source discovery and the
SQLStorm path selection were performed during collection; the fetch script does
not rediscover repository HEADs or choose a fresh SQLStorm sample. To change the
collection, intentionally update the locked source inventory and document the
new selection.

The following checks passed after collection:

- SHA-256 verification of all **7,110 downloaded or locally imported source files**.
- Expected counts for TPC-H, TPC-DS, SQLStorm, DSB, JOB, DuckDB, and Effi-SQL.
- Exactly 300 Effi-SQL records with distinct upstream IDs and nonempty original
  and reference SQL.
- Unique `(dataset, id)` catalog keys and nonempty cataloged files.
- Exactly 1,250 SQLStorm files per schema.

There are 6,047 query entries plus 37 DSB templates. The query files have 5,910
distinct byte-level SHA-256 values, so 137 occurrences repeat an exact query-file
byte sequence elsewhere in the catalog. This is not a semantic-equivalence or
normalized-SQL duplicate count. Keep this overlap in mind when creating training
and evaluation splits.

Apart from the MusicBrainz Q1 smoke check described above, collected queries have
not been executed or independently checked for result correctness, optimizer
equivalence, performance, or compatibility with the target database. Every catalog entry is marked `validation: not_executed`. Upstream
Effi-SQL timing and reference claims are retained as source metadata, not as
measurements reproduced by this project.
