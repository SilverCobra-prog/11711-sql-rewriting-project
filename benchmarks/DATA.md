# Local benchmark data

Data is stored beside the queries in `benchmarks/<query-set>/data/`. Large archives,
databases, generated tables, and build products are ignored by Git. Download
sources, checksums, generation scripts, and inventories remain in the repository.
MusicBrainz is excluded from the active benchmark set; its listed data is retained
locally for historical reproducibility. DSB remains active.

## What is available

| Query set | Local data | Scale / format | Status |
| --- | --- | --- | --- |
| TPC-H | `tpch/data/tpch-sf0.01.duckdb` | SF 0.01, 8 tables, about 4.5 MB | Generated |
| TPC-DS | `tpcds/data/tpcds-sf0.01.duckdb` | SF 0.01, 24 tables, about 12.9 MB | Generated |
| DSB | `dsb/data/sf1/` | SF 1, 24 tables plus generator metadata, about 1.31 GB | Generated |
| JOB / IMDb | `job/data/csv/` | Original 21 CSV tables, about 3.88 GB | Downloaded and extracted |
| SQLStorm | `sqlstorm/data/` | Shared TPC-H/TPC-DS/JOB plus StackOverflow DBA | Downloaded / shared |
| MusicBrainz | `musicbrainz/data/musicbrainz-cmudb2026.db` | Spring 2026 SQLite snapshot, 865 MB | Copied from your homework |
| Effi-SQL | `effi_sql/data/base-table-dumps/` | Three BIRD base PostgreSQL databases; small TPC-H via a local link | Available base data; exact benchmark scale missing |
| DuckDB benchmarks | `duckdb/data/upstream/`, `duckdb/data/external/` | Packaged fixtures, Appian, RealNest, train-services, JSON, temperatures, ClickBench/taxi samples | Development data available; full-scale variants not materialized |

Sizes above are decimal bytes rounded for readability, and exclude compressed
archives unless stated otherwise. TPC-H/TPC-DS use small local development scales;
these do not reproduce published benchmark timings. DSB's generator was run at
SF 1 rather than substituting ordinary TPC-DS data for DSB's correlated data.

`available` means the data files are local. It does not mean every query has been
executed or that PostgreSQL dumps have been restored into a running server.

## Source and preparation details

### TPC-H and TPC-DS

Generated with DuckDB **v1.4.3**, using the `tpch` and `tpcds` extensions:

```sql
CALL dbgen(sf=0.01);
CALL dsdgen(sf=0.01);
```

Separate `.duckdb` files contain each database. Adjacent `.json` files record the
DuckDB version, exact generation SQL, table sizes, scale factor, and file checksum.
Both generators produced nonempty tables. SQLStorm and Effi-SQL can use the same
TPC data after loading it into their chosen database engine; the DuckDB container
file itself is not a PostgreSQL database.

Generator documentation: [TPC-H](https://duckdb.org/docs/stable/core_extensions/tpch)
and [TPC-DS](https://duckdb.org/docs/stable/core_extensions/tpcds).

### DSB

The generator source archive comes from
[microsoft/dsb](https://github.com/microsoft/dsb), revision
`ec9a156ceee923db1114cbe388f6183b53d49787`. All tables were generated together to
retain the generator's cross-table correlations:

```sh
./dsdgen -scale 1 -dir /absolute/path/to/benchmarks/dsb/data/sf1 -terminate N -quiet Y
```

Output includes 24 benchmark `.dat` tables, `dbgen_version.dat`, and 11 `.meta`
files used by DSB. The `.meta` files are retained with the tables.
[dsb/schema.sql](dsb/schema.sql) is copied from the generator's `tpcds.sql`.
Generation metadata and checksums are in `dsb/data/sf1/generation.json`.

The upstream generator targets Linux. Building on this Mac required replacing
`values.h` with `limits.h`, replacing legacy `malloc.h` includes with `stdlib.h`,
defining `MAXINT=INT_MAX`, and accepting legacy implicit declarations as warnings.
The header patches are retained in `scripts/patches/`; the exact flags and
idempotent preparation steps are in `scripts/prepare_benchmark_data.py`.
The random-data generation algorithms were not changed.

### JOB / IMDb

Downloaded the original archive linked by the
[JOB distribution README](https://github.com/gregrahn/join-order-benchmark):
[CWI IMDb archive](https://event.cwi.nl/da/job/imdb.tgz).

The compressed archive is **1,263,193,115 bytes** and expands into 21 CSV tables.
The archive is kept at `job/data/imdb.tgz`; extracted tables are in
`job/data/csv/`. Schema and optional index SQL are under `job/upstream/`.

The download was resumed using four bounded HTTP range requests. The final
archive size and SHA-256 were recorded before extraction; extraction completed
through Python's tar/gzip reader with safe archive-path filtering.

### SQLStorm

SQLStorm queries target four schemas. Its `data/` directory contains relative
symlinks named `tpch`, `tpcds`, and `job` to the corresponding local data folders.
These links do not duplicate the underlying bytes.

For StackOverflow, downloaded the smallest nonempty snapshot linked by
[SQLStorm](https://github.com/SQL-Storm/SQLStorm):

- [StackOverflow DBA archive](https://db.in.tum.de/~schmidt/data/stackoverflow_dba.tar.gz),
  **394,856,465 bytes** compressed, about **1.36 GB** of extracted CSV tables.
- [StackOverflow schema](https://db.in.tum.de/~schmidt/data/stackoverflow_schema.sql).

They are stored under `sqlstorm/data/stackoverflow/`. The archive contains 13 CSV
tables under `tables/stackoverflow_dba/`. The larger Math and full StackOverflow
snapshots were not downloaded. Table loading and engine-specific adjustments are
separate from downloading the source data.

### MusicBrainz: your Spring 2026 homework

Copied `~/Dropbox/15445/placeholder/musicbrainz-cmudb2026.db` into the MusicBrainz
data folder and copied your 13 SQL files into `musicbrainz/queries/spring2026/`.
The database has 15 tables and its SQLite `PRAGMA quick_check` passed. Its SHA-256,
original location, size, and table names are recorded in
[musicbrainz/database.json](musicbrainz/database.json).

This uses the database paired with your actual submission. The official
[Spring 2026 assignment](https://15445.courses.cs.cmu.edu/spring2026/homework1/)
also links the public compressed snapshot, whose published MD5 is
`e0c1d36c1ab4cf5b13afff520b4554a2`. That is a checksum of the compressed download,
not of the copied uncompressed database.

The original third-party MusicBrainz queries remain archived for provenance and
are excluded from the active catalog. See [musicbrainz/README.md](musicbrainz/README.md).

### Effi-SQL

The [Diff-SQL upstream instructions](https://github.com/L-nshpp/Diff-SQL) expect
scaled PostgreSQL dumps for `polar_equipment`, `robot_fault_prediction`, and
`solar_panel`, plus TPC-H at approximately 3 GB. Its repository contains local
placeholders rather than download links for those exact scaled dumps.

Downloaded the public
[BIRD-Interact full database archive](https://drive.google.com/file/d/1V9SFIWebi27JtaDUAScG1xE9ELbYcWLR/view),
as linked by [BIRD-Interact](https://github.com/bird-bench/BIRD-Interact), and
extracted only the three relevant database directories:

```text
effi_sql/data/base-table-dumps/
  polar_equipment_template/
  robot_fault_prediction_template/
  solar_panel_template/
```

Each directory includes PostgreSQL schema/data SQL dumps. Files ending in
`_full.sql` contain consolidated dumps; individual table files are also retained.
Do not restore both forms into the same database and thereby load data twice.
The original ZIP is **17,019,163 bytes**; the selected SQL files total about 21.9 MB.

These are explicitly **base BIRD data**, not a reproduction of Effi-SQL's scaled
data. The local `effi_sql/data/tpch` link points to the small development TPC-H
dataset. The exact scaled BIRD dumps and the 3 GB TPC-H instance remain absent.

### DuckDB benchmarks

Downloaded DuckDB's source archive at the same revision as the query collection,
`aa87a115e8ad8affc3a4ee2e373525cbb2c6efd8`, and extracted its `data/` and
`benchmark/` trees into `duckdb/data/upstream/`. This includes packaged CSV,
Parquet, JSON, and other fixtures, including TrainBenchmark and Advent of Code
inputs, as well as the original setup recipes. The archive is retained locally.

Downloaded these files from the upstream DuckDB data release:

- [City temperatures](https://github.com/duckdb/duckdb-data/releases/download/v1.0/city_temperature.parquet),
  3,959,313 bytes.
- [JSON benchmark data](https://github.com/duckdb/duckdb-data/releases/download/v1.0/jsonbench_file_0001.json.gz),
  135,176,827 bytes.

These are in `duckdb/data/external/`. The same directory also contains the full
Appian database (593 MB), seven RealNest fixtures (about 2.71 GB), the train-services
Parquet fixture (1.77 MB), ClickBench partition `hits_0.parquet` (122 MB), and the
first taxi file `trips_xaa.csv.gz`. ClickBench normally reads 100 partitions; this
local development copy intentionally includes only partition 0. Taxi likewise uses
one original input file rather than the complete multi-file dataset. Local links
also expose the shared TPC-H, TPC-DS, JOB, and StackOverflow data folders.

Many microbenchmarks generate synthetic tables in their `load` blocks. Their
recipes are present, but this preparation did not execute every setup block or
materialize all scale-factor variants. The pinned source also uses newer DuckDB
features than the installed v1.4.3 CLI, so the complete benchmark suite should use
a runner built from that pinned revision.

Initial HEAD requests to several fixture hosts returned HTTP 403. Ranged GET
requests succeeded, and those files were then downloaded and checked against their
advertised byte lengths. [duckdb/data_access_checks.json](duckdb/data_access_checks.json)
records successful GET availability checks.
[duckdb/data_requirements.json](duckdb/data_requirements.json) records the 500
selected workloads, support files, and external URLs. The full ClickBench/taxi
inputs, all synthetic tables, and all original scale-factor variants are not
claimed to be present. Recipes retain upstream paths and URLs; downloading a file
locally does not automatically rewrite those recipes to use it.

## Reproduce and verify

From the repository root:

```sh
# Download configured source assets and extract the archives.
python3 scripts/prepare_benchmark_data.py --download --extract

# Generate small TPC-H and TPC-DS databases using the installed DuckDB CLI.
python3 scripts/prepare_benchmark_data.py --generate --sf 0.01

# Build DSB and generate all of its tables at SF1.
python3 scripts/prepare_benchmark_data.py --dsb

# Prepare the exact MusicBrainz snapshot (reuse local homework copy first).
python3 scripts/prepare_benchmark_data.py --musicbrainz

# Rebuild the query catalog and local data inventory.
python3 scripts/index_benchmarks.py
python3 scripts/report_benchmark_data.py

# Verify the recorded data-file, archive, and local-link checks.
python3 scripts/report_benchmark_data.py --verify
python3 scripts/fetch_benchmarks.py --verify
```

The data script reuses verified downloads and resumes incomplete HTTP transfers.
Archive extraction is separate from starting a database server. Your SQL files are preserved in the repository. The `--musicbrainz` option reuses
the recorded homework copy if available, otherwise downloads and decompresses the
public Spring 2026 snapshot, checking its published compressed MD5 and requiring
its database SHA-256 to match the homework snapshot. The fallback download path
has not been exercised because the local copy was available.

Use `--only job`, for example, to fetch or extract one configured asset.
`data_sources.json` lists the exact URLs and preparation choices.
`data_manifest.json` records downloaded-asset receipts, data-file checksums,
shared links, and a status for every query collection. The packaged DuckDB fixture
tree is covered by its source-archive checksum rather than an individual checksum
for every extracted fixture. Re-running the inventory records the current files;
run `--verify` against an existing manifest before intentionally changing data.
