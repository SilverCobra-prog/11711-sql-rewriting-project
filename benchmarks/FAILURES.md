# Why queries failed in the published DuckDB run

This explains the existing [execution_results.csv](execution_results.csv), not a
new run with relaxed limits. The recorded engine is DuckDB 1.4.3. Of 6,384 entries,
5,486 succeeded, 545 errored, and 353 timed out. Every row includes the original
SQL, executed SQL, error, phase, and a stable `query_index`.

## Minimal repairs now applied by the runners

The [compatibility map](duckdb_compatibility.json) records **116 query-specific
SQL adaptations**, each guarded by the original file's SHA-256. Original SQL,
catalog entries, generated DSB files, and the historical CSV remain unchanged.
Both runners apply the same map and record `compatibility_notes`, executed SQL,
and its checksum; new run metadata records the map checksum.

The adaptations quote the `at` alias in JOB and SQLStorm, resolve the three DSB
column errors, translate the specific Effi-SQL date-format patterns, name scalar
columns from `unnest`/`generate_series`, and use DuckDB `rowid` where seven
Effi-SQL cases use PostgreSQL `ctid` only for internal row identity. Physical row
IDs are not returned by those cases; PostgreSQL's physical ordering is not
reproduced. PostgreSQL `Day` formatting retains its space padding. Two subsequent
SQLStorm grouping errors add a column determined by an already grouped primary
key; one positive `ON ... = ANY(list)` predicate becomes `list_contains` with the
same true/false match behavior, including null-containing arrays.

The runner also expands `${BENCHMARK_DIR}` to each case's isolated writable
directory for both setup and execution. **All 20 affected fixture cases now
execute successfully.** Fixture setup and query SQL are kept separate.

Validation: **116/116 adapted queries pass EXPLAIN** against the local native
databases; **53/53 targeted cases executed successfully**, covering all 20 path
repairs, all four JOB repairs, all three DSB repairs, and 26 Effi-SQL cases.
See [compatibility_validation.json](compatibility_validation.json) for indexed
observations. EXPLAIN validates parsing/binding/planning, not successful execution
or answer equivalence. No full collection rerun has replaced the old CSV.

Recheck the adapters and runner behavior with:

```sh
uv run --with duckdb==1.4.3 python -m unittest discover -s scripts -p 'test_*.py'
```

Remaining cases that require engine features or substantial semantic rewrites
still report their errors: for example correlated subqueries in non-inner join
conditions, some recursive `USING KEY` forms, VARIANT setup, and grouping errors
without a verified primary-key dependency. Increasing resource budgets does not
fix those. The explanations below describe the historical failures.

## Retest of the other 409 errors

The [separate retest CSV](error_retest_409.csv) covers the 409 historical error
cases outside the compatibility validation population. **90 succeeded and 318
still errored**. Index **1683**, SQLStorm `v1.0/job/queries/21856`, was canceled
after running uncapped for over nine hours, when the full active-set run with a
one-hour deadline replaced it. Its status is `canceled`, not a measured timeout,
and no execution time was fabricated. See the [summary](error_retest_409.summary.json).
The new [full profiled run](execution_profiled_1h.csv) retests it with a hard
one-hour case budget and preserves resource telemetry.

The 318 observed errors comprise 50 DuckDB fixture/query cases, 21 Effi-SQL cases,
and 247 SQLStorm cases. The selection contains neither MusicBrainz nor DSB.
Two independent serial workers overlapped to avoid holding the rest of the
population behind the long-running case. Runtimes describe execution coverage,
not isolated performance. The original 353 timeout cases and the 83 additional
EXPLAIN-only adaptations were not part of this retest.

The active set now excludes MusicBrainz and retains DSB. Historical CSVs and
query indices are preserved. Re-export checkpointed observations manually with
`python3 scripts/report_error_retest.py`; run metadata identifies both execution
passes and the CSV includes each case's previous error for comparison.

| Dataset | Successful | Errors | Timeouts |
| --- | ---: | ---: | ---: |
| TPC-H | 22 | 0 | 0 |
| TPC-DS | 99 | 0 | 0 |
| JOB | 109 | 4 | 0 |
| DSB | 34 | 3 | 0 |
| MusicBrainz Spring 2026 | 13 | 0 | 0 |
| SQLStorm | 4,270 | 394 | 336 |
| DuckDB benchmarks | 388 | 97 | 15 |
| Effi-SQL, including 300 references | 551 | 47 | 2 |

## Resource limits

The historical sweep imposed five seconds per query, five seconds for setup,
1 GB memory and 1 GB spill per worker, with four workers sharing the machine.
There were **69 error rows containing `Out of Memory`**: 66 SQLStorm and three
DuckDB cases. These explicitly exhausted the configured memory budget; they do
not demonstrate that the queries require more memory than the machine has.

The **353 timeout rows** reflect the run's deadlines. Concurrent contention,
planning, computation and fetching results can all contribute. A timeout alone
does not identify the slow operator or prove that a query would never finish.
Some timeout messages also contain memory errors because the deadline fired
while an error was being processed. New runner defaults remove these artificial
budgets; a fresh run is needed to learn which cases now complete. Physical RAM
and disk remain finite.

## SQL dialect and engine limitations

- JOB indices **1155–1158** (`15a`–`15d`) use the unquoted alias `at`, which the
  pinned engine rejects in these statements. This is a parsing problem before
  query execution. Quoting or renaming the alias is a possible compatibility fix.
- Effi-SQL includes PostgreSQL assumptions. There are 15 error rows mentioning
  `to_char` and seven mentioning `ctid`. DuckDB lacks those functions or the
  PostgreSQL physical-row identifier in this environment. Other cases use
  unsupported functions or expect a different result shape from `unnest` or
  `generate_series`. These need SQL adaptation with correctness checks.
- SQLStorm has 78 errors saying `Cannot perform non-inner join on subquery!`
  and 29 saying `UNNEST not supported here`. The engine cannot bind/plan those
  constructs as written. Other cases violate DuckDB's grouping rules or use
  syntax it does not accept. For example index **1340** hits the non-inner join
  limitation, and index **3113** hits the `UNNEST` limitation.
- The collected DuckDB benchmark sources exercise features that the pinned
  1.4.3 engine does not accept in these forms: recursive `USING KEY` with
  `UNION ALL`, VARIANT-table creation, configuration options, logging levels,
  and newer aggregate syntax. For example index **392** rejects recursive
  `UNION ALL` with `USING KEY`. Updating the engine may help particular cases,
  but should be tested as a separate versioned run.

These counts are substring observations from error messages, not disjoint root
cause totals. The message establishes the immediate failure; it does not prove
that fixing it would expose no further problems.

## DSB name resolution and schema mismatch

All three DSB errors occur before successful execution:

| Index | Template | Recorded cause | Candidate repair |
| ---: | --- | --- | --- |
| 8 | query072 | `d_week_seq` is ambiguous | Qualify the intended date alias |
| 20 | query030 | `c_last_review_date_sk` is missing | Reconcile the template with the loaded schema's `c_last_review_date` |
| 26 | query058 | `item_id` is ambiguous | Qualify the intended item relation |

The compatibility map now applies these edits. Query030 casts the loaded
review-date key to an integer and preserves the template's projected column name;
the other two edits qualify ORDER BY with the relation selected by the query.

## Fixture setup and runner problems

There are **57 setup-stage error rows** in the DuckDB collection. Of these,
**27 have `query_status=ok`**: the query ran, but setup did not finish successfully,
so the overall entry correctly remains an error. Its timing is not a valid
successful benchmark measurement.

**20 rows contain an unresolved `${BENCHMARK_DIR}` path.** The runner did not
substitute that benchmark variable before fixture creation. This is a runner
setup bug, not a flaw in those query files or a resource-limit failure. Other
setup failures involve the five-second setup deadline or unsupported engine
features; missing tables can then be secondary consequences of failed setup.
The directory substitution is now repaired; removing limits alone would not
repair unresolved paths or unsupported features.

The raw error column is the source of truth for each indexed case. Resource
defaults and compatibility handling have now changed, but the historical SQL,
CSV, and run metadata are preserved. No complete unlimited rerun has been
performed as part of this change.
