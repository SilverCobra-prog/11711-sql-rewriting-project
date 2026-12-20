# Running SQL benchmarks in DuckDB

Start with the [dataset setup guide](DATA.md) to get the raw tables or generate
small TPC databases. The [collection notes](COLLECTION.md) describe the SQL
sources and the [catalog](catalog.jsonl) lists the queries.

Use [repeated timings](#run-repeated-baseline-timings-per-dataset) to measure
one dataset. The full profiling run below covers all active queries and records
setup failures, timeouts and resource usage as well as execution time.

## Completed run and active exclusions

The [profiled run](execution_profiled_fair.csv) is complete for the **6,369 active
executions**: **6,029 succeeded and 340 errored**. Query indices **1683** and
**3571** are excluded and marked `too_long` in
the 6,371-row audit CSV. Their source SQL and all previous profiles remain on disk.
[query_exclusions.json](query_exclusions.json) keeps them out of regenerated
active catalogs; [catalog.excluded.jsonl](catalog.excluded.jsonl) records the reason.
MusicBrainz stays excluded and DSB stays active.

Excluding those two queries, the sum of recorded case wall times is
**5,992.025 seconds (1h 39m 52s)**, including setup and profiling; recorded SQL
execution/fetching sums to **4,440.673 seconds (1h 14m 1s)**. Case wall time is
available for all 6,369 cases. SQL execution measurements are available for 6,335;
queries that failed before execution have no execution time. These are sums of
per-case measurements, not uninterrupted end-to-end elapsed time: queue pauses,
scheduler/export overhead, and time spent on the excluded queries are omitted.

## Previous queue policy: five-minute first pass, deferred retries last

The **rewritten SQL experiment** adds a separate 4× execution cutoff and
result comparisons. These do not change the
completed original-query baseline above. See
[OUTPUT_EQUIVALENCE.md](OUTPUT_EQUIVALENCE.md) and
[BLIND_REWRITE_PASS.md](BLIND_REWRITE_PASS.md) for that experiment's current rules.

The completed queue run is recorded in [execution_profiled_fair.csv](execution_profiled_fair.csv).
It carries forward completed profiles from the earlier one-hour run rather than
repeating those queries. The scheduler uses one worker and processes every
untouched query with a **300-second case limit**. A timed-out first attempt is
killed, marked `deferred`, and appended to a separate retry queue. No deferred
retry starts while any untouched query remains. Each deferred case then gets
**one final attempt with the original 3,600-second limit**. A failed retry becomes
a terminal timeout; cases are not requeued forever.

The command below documents the pre-exclusion run configuration; its original
catalog is archived in the run provenance. It is not a command to re-enable the
two excluded queries in the current set.

```sh
uv run scripts/run_fair_benchmarks.py \
  --previous-run benchmarks/results/full-profile-1h \
  --work-dir benchmarks/results/full-profile-fair \
  --output benchmarks/execution_profiled_fair.csv \
  --slice-seconds 300 --retry-seconds 3600 --defer-index 3571
```

The 3,556 carried success/error outcomes remain final. Query 1683's previous
one-hour timeout and query 3571's interrupted attempt are queued for the retry
pass. Query 1683 was actually stopped after **3,600.1 seconds**; its prior stale
per-query state file did not reflect the parent watchdog's timeout outcome.

Both budgets include setup, diagnostics, planning, execution and result fetching.
All attempts retain the same CPU, memory, disk-I/O, plans, profiles and logs as
described below. Every new attempt has a unique directory under
`benchmarks/results/full-profile-fair/attempts/`; `attempts.jsonl` records its actual
outcome and queue disposition. Retrying never overwrites the five-minute attempt.
Previously completed rows keep their original time budgets and diagnostic paths.

The live CSV and summary distinguish `pending`, `deferred`, and final statuses.
`completed` counts terminal outcomes only. `progress.json` lists untouched and
retry queue lengths, the currently running query and pass, its PID, start time,
and deadline. Add `--resume` with identical arguments to reconstruct the queues
from the attempt journal after an interruption; new attempt directories preserve
partial diagnostics from an interrupted execution.

## Full run with one-hour deadlines and detailed diagnostics

The current active set has **6,369 executions**: 6,069 catalog entries plus 300
Effi-SQL references. DSB remains included; MusicBrainz is excluded. Start a fresh
instrumented run with:

```sh
uv run scripts/execute_all_queries.py --profile --workers 1 \
  --timeout 3600 --setup-timeout 3600 --case-timeout 3600 \
  --output benchmarks/execution_profiled_1h.csv \
  --work-dir benchmarks/results/full-profile-1h
```

The **one-hour case budget includes startup, fixture setup, diagnostics, planning,
execution, and fetching all result rows**. A parent watchdog terminates the worker
at that deadline, with up to two seconds for termination before a forced kill.
Query and setup interruption timers also respect the remaining case budget.
Memory and spill remain practically unbounded; engine threads are automatic.
Each case runs once, without warmups, in a separate worker process.

`execution_profiled_1h.csv` and its `.summary.json` / `.run.json` files refresh
about every ten seconds. Unfinished entries are `pending`, with empty execution
metrics. The final metadata sets `complete=true`. The checkpoint and
`progress.json` under the work directory identify completed and running indices.

Each `queries/<six-digit-index>/` directory contains:

- `input.json`, `executed.sql`, and `outcome.json`: source and executed SQL,
  identity/checksums, fixture plan, process ID, status, timings, and errors.
- `context.json`, `context_after.json`, and `profiling_settings.json`: engine
  version, extensions, full settings, database sizes, and enabled metric flags.
  `database_reference.json` links to the database schema, columns, constraints,
  indexes, views, row groups, compression, and storage statistics. Native database
  metadata is shared under `databases/`; fixture metadata is per case.
- A numbered directory for **every executed statement**, including setup:
  `query.sql`, `statement.json`, full `profile.json`, and `resources.jsonl`.
  Logical, optimized, and physical JSON plans are saved before execution.
  Each profile retains every metric DuckDB emits in detailed mode, including
  operator trees/timings/cardinalities, optimizer and planner timings, CPU time,
  latency, bytes read/written, result sizes, peak buffer memory, and peak spill.
- `logs.json`: DuckDB debug-level logs. Structured engine errors and result column
  schemas are retained in statement records. Complete result rows are drained
  and counted; result datasets are not exported.
- `metrics.json`: headline SQL execution metrics, also flattened into the CSV.

The OS telemetry samples every **250 ms**, plus statement endpoints:

| Measurement | Scope and units |
| --- | --- |
| `execution_ms` | Wall time executing and draining SQL statements; excludes the separate EXPLAIN and context snapshots |
| `runtime_ms` | Query-phase wall time including diagnostic/EXPLAIN overhead |
| `case_wall_ms` | Parent-observed total case wall time, including setup, diagnostics and process cleanup |
| `cpu_user_seconds`, `cpu_system_seconds` | Process CPU time accumulated across all threads during SQL execution |
| `cpu_utilization_percent` | Average process CPU usage; 100% means one logical core, and parallel execution can exceed 100% |
| `cpu_utilization_machine_percent` | Process utilization normalized by the machine's logical CPU count |
| `peak_rss_bytes` | Maximum sampled resident process memory during SQL execution, including pre-existing connection buffers |
| `disk_read_bytes`, `disk_write_bytes` | Per-process OS storage I/O byte deltas during SQL execution; macOS uses `proc_pid_rusage`, Linux uses `/proc/self/io` |
| `duckdb_*` metrics | DuckDB's own counters, preserved separately from OS measurements |

Cache-served reads may legitimately produce zero physical disk reads. RSS differs
from DuckDB buffer-manager memory; process-lifetime high-water RSS is additionally
retained in statement telemetry. CPU, memory, and I/O measurements include
profiling/sampling overhead; they are not isolated, repeated performance trials.

Timed-out or failed queries may not emit a DuckDB profile. Missing metrics stay
empty, not zero. OS time-series samples survive a forced termination; recovered
metrics are marked `metrics_partial=true` and describe the last observed sample,
not a fabricated completed execution. Parse failures have an error and total case
time but no SQL execution profile. The one-hour bound also covers EXPLAIN, which
can itself be expensive.

Pinned runner/helper sources, the active catalog, database receipts, compatibility
map, and exact task population are saved under `provenance/`. Large profiles and
time series live in the Git-ignored work directory. Detailed profiling follows
the [DuckDB 1.4 profiling documentation](https://duckdb.org/docs/1.4/dev/profiling).

## Run the complete execution index

From the repository root:

```sh
# Once per machine, install the official extensions used by fixture setup.
uv run --with duckdb==1.4.3 python -c "import duckdb; c=duckdb.connect(); c.execute('INSTALL tpch; INSTALL tpcds; INSTALL sqlite; INSTALL httpfs; INSTALL inet;')"

uv run scripts/execute_all_queries.py \
  --output benchmarks/results/unlimited.csv \
  --work-dir benchmarks/results/all-query-unlimited
```

This attempts **6,369 entries**: the 6,069 active catalog entries, with all 37 DSB
templates instantiated, plus 300 Effi-SQL reference rewrites. MusicBrainz is
excluded; its 13 entries and source/data files are retained for provenance.
Numeric query indices retain their historical values, with gaps for excluded entries. Archived third-party MusicBrainz solutions, schema files, and unselected
upstream benchmark files are not active evaluation queries.

Current runner defaults have **no query deadline, no setup deadline, no outer
worker deadline, no spill quota, and no practical memory cap**. DuckDB selects its
thread count automatically; the sweep runs one case at a time. The memory setting
is `1000000TB` (about 888 PiB), because DuckDB 1.4.3 interprets `-1` as its normal
80%-of-RAM default. Spill uses `-1`, which DuckDB interprets as unlimited.
Physical RAM, available disk, and OS limits still apply.

Optional `--threads`, `--memory`, `--spill`, `--timeout`, and `--setup-timeout`
restore explicit bounds; `--workers` changes sweep concurrency. An outer watchdog
is enabled only when both sweep deadlines are supplied. Resource-setting statements
inside upstream fixture setup are skipped and noted, so they cannot silently
reinstate memory, spill, or thread caps. Dataset scales, collected
subsets, and SQL `LIMIT` clauses are unchanged. The old CSV and its metadata are
historical and have not been rerun or relabeled. Choose a fresh work directory
for new settings; historical checkpoints cannot resume with changed settings.

See [FAILURES.md](FAILURES.md) for the recorded failure causes and concrete query
indices. Removing resource caps addresses only one category of failures.

Both runners now apply the same [minimal compatibility map](duckdb_compatibility.json)
to specific query files, guarded by source checksums. Collected source SQL remains
unchanged; `compatibility_notes`, executed SQL, and its checksum disclose the
adaptations in new results. Run metadata includes the map checksum. A changed
source file fails its guard until its compatibility edit is reviewed. DSB fixes
apply after template instantiation. Fixture `${BENCHMARK_DIR}` paths resolve to
the case's isolated writable directory. See the failure report for fixes,
validation coverage, and remaining engine limitations.

The historical 6,384-case run published these outputs:

- [execution_results.csv](execution_results.csv): a stable numeric index, dataset,
  query ID and role, source and executed SQL, checksums, database, status, phase,
  elapsed time, returned row count, setup notes, and error details.
- [execution_results.summary.json](execution_results.summary.json): status counts
  for the whole collection and each dataset.
- [execution_results.run.json](execution_results.run.json): engine version, runner
  and catalog checksums, resource limits, timestamps, and measurement settings.
- [execution_databases.json](execution_databases.json): native database receipts,
  source/load notes, row counts, and checksums.

The published historical run used one execution, zero warmups, one engine thread, a 1 GB DuckDB memory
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

To retest a specific population while preserving its original numeric indices,
pass `--query-indices` with a JSON array of indices. The 409-case error retest
excludes cases already covered by the compatibility validation's EXPLAIN or
execution checks:

```sh
uv run scripts/execute_all_queries.py \
  --query-indices benchmarks/error_retest_409.indices.json \
  --output benchmarks/error_retest_409.csv \
  --work-dir benchmarks/results/error-retest-409
```

Use `--resume` to continue that run with identical code and settings. A completed
run exports separate CSV, summary, and metadata files. Selection-file and query
index checksums identify the exact population; historical results remain intact.

## Prepare native databases once

After downloading the raw data, import it into DuckDB.

```sh
uv run scripts/benchmark_duckdb.py prepare \
  --datasets job dsb stackoverflow effi_sql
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
| MusicBrainz (excluded; retained locally) | `musicbrainz/data/musicbrainz-spring2026.duckdb` |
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
uv run scripts/benchmark_duckdb.py run --dataset effi_sql
```

Defaults are one warmup, three measured executions, automatic engine thread
selection, practically unlimited memory, unlimited spill, and no execution deadline. It reports median, minimum,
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

# An externally generated concrete SQL workload.
uv run scripts/benchmark_duckdb.py run --dataset dsb \
  --query-dir /path/to/generated/sql --database benchmarks/dsb/data/dsb-sf1.duckdb
```

MusicBrainz is excluded from both active runners. Its files and historical
results remain available for provenance; the excluded catalog retains its 13
original query indices.

## DuckDB's own 500 fixture-based workloads

These queries do not share one schema. The complete sweep resolves each selected
definition's templates, arguments, included setup, required extensions, and load
scripts. It uses a fresh in-memory database per workload, locally downloaded
fixtures, and setup with optional explicit deadlines. The IMDb cases reuse the prepared JOB database.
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
