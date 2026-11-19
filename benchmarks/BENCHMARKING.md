# Running the query collections in DuckDB

The repository contains collected SQL, local data, native DuckDB imports, and two
execution tools. Data collection alone did not make every upstream workload
compatible with DuckDB. SQL and setup failures are reported explicitly.

## Run the complete execution index

From the repository root:

```sh
# Once per machine, install the official extensions used by fixture setup.
uv run --with duckdb==1.4.3 python -c "import duckdb; c=duckdb.connect(); c.execute('INSTALL tpch; INSTALL tpcds; INSTALL sqlite; INSTALL httpfs; INSTALL inet;')"

uv run scripts/execute_all_queries.py \
  --workers 4 --threads 1 --memory 1GB --timeout 5 --setup-timeout 5
```

This attempts **6,384 entries**: the 6,084 active catalog entries, with DSB templates
instantiated, plus 300 Effi-SQL reference rewrites. The 13 MusicBrainz files are all
included. Archived third-party MusicBrainz solutions, schema files, and unselected
upstream benchmark files are not active evaluation queries.

The published outputs are:

- [execution_results.csv](execution_results.csv): a stable numeric index, dataset,
  query ID and role, source and executed SQL, checksums, database, status, phase,
  elapsed time, returned row count, setup notes, and error details.
- [execution_results.summary.json](execution_results.summary.json): status counts
  for the whole collection and each dataset.
- [execution_results.run.json](execution_results.run.json): engine version, runner
  and catalog checksums, resource limits, timestamps, and measurement settings.
- [execution_databases.json](execution_databases.json): native database receipts,
  source/load notes, row counts, and checksums.

Each case gets one execution, zero warmups, one engine thread, a 1 GB DuckDB memory
limit, and a five-second query deadline. Fixture setup has a separate five-second
budget. Up to four cases run concurrently. Each worker has its own temporary
directory with a 1 GB spill limit and is killed if its outer deadline is exceeded.
Every result is checkpointed under the Git-ignored
`benchmarks/results/all-query-execution/` directory. Resume an interrupted sweep
with the same command plus `--resume`; the script checks that the runner, catalog,
query count, version, and settings match before resuming.

**This is an execution-coverage sweep, not a warmed, isolated performance
benchmark.** Parallel contention, cache state, one sample, and the small dataset
scales affect the recorded times. A failed or timed-out query is not assigned a
successful latency. `status=ok` requires both successful setup and successful
query execution. `query_status` separately records an attempted query when fixture
setup failed. Read the `phase` and `error` columns to distinguish SQL errors,
missing/unsupported setup, resource limits, and worker failures.

The recorded run completed all 6,384 entries: **5,486 succeeded, 545 errored, and
353 timed out**. These counts include the 300 separately labeled reference queries.
For worker-level timeouts, `query_status=unknown`: the worker could not return a
confirmed query result or timing, and its SQL columns identify the intended input.
The original `catalog.jsonl` remains the collection inventory; run-specific
execution outcomes are recorded in the CSV rather than changing its collection
validation labels.

The CSV contains quoted multiline SQL and error messages; use a CSV reader rather
than counting physical lines. The `(dataset, query_id, role)` key is unique.
`role=reference` identifies Effi-SQL optimized references; do not mix these with
original inputs when reporting baseline coverage.

Verify the complete published export against the repository sources with:

```sh
python3 scripts/verify_execution_results.py
```

## Prepare native databases once

The following imports have already been performed in this workspace. On a machine
with the downloaded raw data, reproduce them with:

```sh
uv run scripts/benchmark_duckdb.py prepare \
  --datasets job dsb stackoverflow musicbrainz effi_sql
```

Both tools declare and pin their Python dependency to **DuckDB 1.4.3**. `uv` makes
that Python environment automatically; it does not depend on the system Python
having the `duckdb` module installed. The standalone `duckdb` CLI is also usable
for manual queries.

| Input family | Native database used |
| --- | --- |
| TPC-H | `tpch/data/tpch-sf0.01.duckdb` |
| TPC-DS | `tpcds/data/tpcds-sf0.01.duckdb` |
| JOB | `job/data/job.duckdb` |
| DSB | `dsb/data/dsb-sf1.duckdb` |
| SQLStorm: TPC-H / TPC-DS / JOB | The same three databases above |
| SQLStorm: StackOverflow | `sqlstorm/data/stackoverflow/stackoverflow-dba.duckdb` |
| MusicBrainz | `musicbrainz/data/musicbrainz-spring2026.duckdb` |
| Effi-SQL: TPC-H | The shared small TPC-H database |
| Effi-SQL: other schemas | `effi_sql/data/{solar_panel,robot_fault_prediction,polar_equipment}-base.duckdb` |

Paths in this table are relative to `benchmarks/`. Native databases and their
`.load.json` receipts live beside the original data and are ignored by Git.

JOB, DSB, and StackOverflow imports preserve declared column types, primary keys,
and `NOT NULL` declarations; foreign keys are omitted. No extra secondary indexes
are created. CSV imports are strict and do not skip malformed rows. JOB uses its
backslash-escape CSV format; StackOverflow uses doubled quotes; DSB uses unquoted,
pipe-delimited data. Each load receipt contains table row counts and a database
checksum, and completed imports run `ANALYZE`.

MusicBrainz is copied from your matching Spring 2026 SQLite snapshot into 15 native
DuckDB tables through the SQLite extension. SQLite indexes are not copied. This
lets native DuckDB timings exclude repeated scanning of the SQLite file.

The BIRD base import reads `CREATE TABLE` and `INSERT` statements from each
consolidated PostgreSQL dump. It maps the `public` schema to DuckDB's `main` schema
and PostgreSQL `jsonb` column declarations to DuckDB `JSON`. It does not copy
PostgreSQL ownership, sequences, defaults, indexes, or constraints added through
`ALTER` statements. This is development data, not the exact scaled Effi-SQL
environment or a validation of PostgreSQL/DuckDB semantic equivalence.

DSB preparation additionally builds the upstream `dsqgen` tool and generates
**one SQL instance for each of its 37 templates**, at SF1 with seed 997 and uniform
parameter distribution. Files and generation provenance are under
[dsb/queries/sf1-seed997](dsb/queries/sf1-seed997/). Relative generator paths avoid
the legacy tool's short parameter buffers. Original templates remain unchanged.

See [DATA.md](DATA.md) for data download commands and the reduced local scales.

## Run repeated baseline timings per dataset

Use the second tool for sequential query runs with a warmup and repeated samples:

```sh
uv run scripts/benchmark_duckdb.py run --dataset tpch
uv run scripts/benchmark_duckdb.py run --dataset tpcds
uv run scripts/benchmark_duckdb.py run --dataset job
uv run scripts/benchmark_duckdb.py run --dataset dsb
uv run scripts/benchmark_duckdb.py run --dataset sqlstorm
uv run scripts/benchmark_duckdb.py run --dataset musicbrainz
uv run scripts/benchmark_duckdb.py run --dataset effi_sql
```

Defaults are one warmup, three measured executions, four engine threads, a 2 GB
memory limit, and a 30-second deadline per execution. It reports median, minimum,
maximum, all timing samples, row counts, and errors. A new timestamped directory
under `benchmarks/results/` contains JSONL, CSV, settings, and coverage counts.

Timing includes planning/execution and draining every result row. Connection
startup and data import are excluded. Multi-statement query files execute and
drain every `SELECT`. Results are not compared against an expected answer, so
`ok` means successful execution rather than verified correctness or equivalence.

Examples:

```sh
# Short trial before running all 5,000 SQLStorm inputs.
uv run scripts/benchmark_duckdb.py run --dataset sqlstorm --limit 20

# Only SQLStorm's StackOverflow schema.
uv run scripts/benchmark_duckdb.py run --dataset sqlstorm \
  --query '^v1.0/stackoverflow/' --timeout 10

# More stable repetitions for an individual TPC-H query.
uv run scripts/benchmark_duckdb.py run --dataset tpch \
  --query 'queries/q01$' --threads 1 --warmup 2 --repeats 10

# Include all 13 MusicBrainz files, including the three SQLite variants.
uv run scripts/benchmark_duckdb.py run --dataset musicbrainz \
  --include-sqlite-variants

# An externally generated concrete SQL workload.
uv run scripts/benchmark_duckdb.py run --dataset dsb \
  --query-dir /path/to/generated/sql --database benchmarks/dsb/data/dsb-sf1.duckdb
```

The sequential runner normally selects ten MusicBrainz questions: Q1 plus the
nine DuckDB files, avoiding double-counting Q2/Q3/Q4 variants. The complete indexed
execution sweep deliberately runs all 13 files.

## DuckDB's own 500 fixture-based workloads

These queries do not share one schema. The complete sweep resolves each selected
definition's templates, arguments, included setup, required extensions, and load
scripts. It uses a fresh in-memory database per workload, locally downloaded
fixtures, and bounded setup. The IMDb cases reuse the prepared JOB database.
TPC generator calls in setup are reduced to SF0.01. ClickBench uses the downloaded
partition 0 and taxi uses its downloaded original input file. These deviations
are recorded in the CSV's setup mode/notes.

Fixture file locations may be substituted in execution copies to use local data
and isolated output directories. Both `source_sql` and `executed_sql`, with their
checksums, are retained. Ordinary dataset query SQL is not translated or repaired.
Generated DSB SQL is also recorded separately from its source template.

The sequential runner cannot infer a common database for all 500 cases; either
use the complete sweep or provide an appropriate prepared database for one case:

```sh
uv run scripts/benchmark_duckdb.py run --dataset duckdb \
  --query '^appian_benchmarks/q02$' \
  --database benchmarks/duckdb/data/external/appian_benchmark_data.duckdb
```

For upstream-scale measurements, use DuckDB's native benchmark runner built from
the pinned source archive. From the repository root:

```sh
mkdir -p benchmarks/duckdb/data/source
tar -xzf benchmarks/duckdb/data/duckdb-source.tar.gz \
  -C benchmarks/duckdb/data/source --strip-components=1
cd benchmarks/duckdb/data/source
BUILD_BENCHMARK=1 BUILD_TPCH=1 make
build/release/benchmark/benchmark_runner --list
build/release/benchmark/benchmark_runner benchmark/micro/nulls/no_nulls_addition.benchmark
```

That native build has not been performed here. Its original cases can generate
larger data or fetch remote inputs; local downloaded samples do not automatically
replace its original setup. The pinned upstream source also contains features
newer than the 1.4.3 Python engine used by the indexed sweep.

## Known interpretation limits

- SQLStorm targets multiple engines. For example, PostgreSQL allows some grouping
  through primary-key functional dependencies that DuckDB rejects. Such errors
  remain visible; queries are not silently changed to make them pass.
- Effi-SQL contains PostgreSQL-specific inputs such as `ctid`; these may fail in
  DuckDB. Its base-data results do not reproduce the published scaled benchmark.
- One generated DSB instance per template is a development workload, not the full
  configurable workload distribution from the DSB paper.
- A five-second timeout or 1 GB execution limit indicates this run's resource
  policy, not a proof that the query cannot execute with different resources.
- Rewriting experiments must check result equivalence separately and benchmark
  original/rewrite pairs on the same database, engine version, and settings.

Implementation references: [DuckDB Python DB API](https://duckdb.org/docs/clients/python/dbapi)
and [CSV import options](https://duckdb.org/docs/1.4/data/csv/overview).
