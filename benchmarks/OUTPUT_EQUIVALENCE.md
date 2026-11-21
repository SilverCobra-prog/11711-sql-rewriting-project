# Output comparison and the 4x execution cutoff

## Scope and artifact map

The user requested both (1) killing rewritten queries after four times the
original execution time and (2) marking output equivalence in the CSV. Queries
and benchmark measurements are retained. A mismatch does not trigger query
repair, another model call, removal, or replacement of benchmark timings.

| Artifact | Purpose |
| --- | --- |
| `execution_profiled_fair.csv` | Completed original-query baseline |
| `ministral_14b_blind_pass1.csv` | First rewrite attempt and its benchmark outcomes |
| `ministral_14b_retry1.csv` | Second attempts for 153 initially invalid generations |
| `ministral_14b_combined.csv` | All 6,369 indices, with retry provenance and live output-comparison columns |
| `ministral_14b_equivalence.csv` | Compact per-index equivalence status and reason |
| `ministral_14b_equivalence.summary.json` | Checked count, outcome counts, status and update time |
| `ministral_14b_timing_comparison.csv` | Baseline/rewrite execution differences and correctness qualification |
| `results/ministral-14b-equivalence/equivalence.jsonl` | Append-only local comparison checkpoint |

`COLLECTION.md` documents collection and provenance; `DATA.md` documents local
datasets; `BENCHMARKING.md` documents execution and resource measurement;
`BLIND_REWRITE_PASS.md` documents model selection, prompts, concurrency and retries.
Raw local artifacts remain Git-ignored. No authentication tokens are committed.
Timing-change formulas and the separately requested Qwen3.8-27B model selection
are documented in [QWEN_27B_PASS.md](QWEN_27B_PASS.md). The new local Qwen
generation pass is running; existing Ministral output checks continue independently.

## Four times the original execution time

The per-query limit is `4 * original.execution_ms`, using a successful, finite,
positive original measurement from `execution_profiled_fair.csv`. It covers SQL
execution and fetching all result rows, summed over all query statements.
Worker startup, fixture setup, separate EXPLAIN collection, profile export, and
output comparison bookkeeping do not consume this clock.

An interruption timer calls DuckDB's `interrupt()` while SQL executes. A shared
monotonic execution clock also lets the parent terminate an unresponsive worker.
The existing case deadlines remain an outer bound. Interrupts and process
scheduling have finite resolution, so tiny millisecond budgets can overshoot
slightly; there is no added minimum execution allowance. Missing or unsuccessful
original timings cannot establish a comparable 4x baseline, so those rows keep
the prior 5-minute first-attempt / 1-hour final-retry case deadlines.

The result status is `regression_limit`, with `regression_limit_ms` and factor 4
in the CSV. It is terminal and does not enter the long-retry queue. Sidecars
preserve available diagnostics; an external kill can leave partial metrics.
`regression_limit_applied` distinguishes new limited attempts from historical
measurements taken before the rule existed.

Query 4254 was stopped live when the user introduced this rule. Its original SQL
took approximately 5.304 ms; its cutoff is approximately 21.217 ms. Its recorded
long elapsed time reflects execution **before** the policy was introduced, not a
claim that this timer had already been active. The earlier stop and attempt
records remain in the journal. Query 4965 then stopped under the new timer on
resume. Completed earlier success/error/timeout measurements were not rerun or
retrospectively described as killed.

## How outputs are compared

`verify_rewrite_results.py` waits for both benchmark queues to finish, then uses
one separate DuckDB worker at a time. It does not overlap a SQL benchmark worker.
It reads the combined CSV and preserves its SQL, identity, error, latency and
resource columns while adding comparison annotations. Comparison execution is
not included in the saved benchmark timings.

For an eligible entry, the worker prepares the fixture once and runs the
original compatibility-adjusted input SQL and rewritten SQL on the **same
connection and data**. Thus a randomized fixture is shared by both executions,
rather than being regenerated independently. Native databases remain read-only;
the same fixture localization and external-access controls are used. Every
result-producing SELECT statement is compared with its corresponding statement.

1. Column names, column order, and DuckDB output types must match.
2. All rows are fetched in batches of 10,000. Values are encoded with explicit
   type tags and lengths. NULLs, exact finite floating values, decimals, text,
   binary values, dates/times, supported nested values and UUIDs are retained.
   Floating values are not rounded to a tolerance. NaNs and signed zero are
   normalized consistently with equality, and decimal encoding avoids precision
   rounding.
3. A temporary SQLite table counts each complete encoded row: +1 for original
   output and -1 for rewritten output. Every count must be zero and total row
   counts must match. This checks duplicates exactly; it is not a set-only
   comparison, sample, or probabilistic result hash. SQLite permits large
   comparisons without keeping both complete outputs in Python memory.
4. DuckDB's SQL AST identifies an outer `ORDER BY`, separately from window or
   subquery ordering. For ordered output, the verifier also compares exact row
   positions. If multisets match but order differs, it reports `not_verified`
   because ties may legally permute rows and need additional analysis.
5. All statement results must pass. Temporary comparison storage is deleted
   afterwards. New per-case `equivalence.json` sidecars retain comparison details;
   the append-only journal retains every finished verdict.

## CSV meanings

| `equivalence_status` | Meaning |
| --- | --- |
| `equivalent` | All supported result sets, schemas, duplicates, and required row ordering matched on the loaded data |
| `different` | An observed column/type, row-value, duplicate-count, or statement-count mismatch |
| `not_verified` | Pending, no valid rewrite, unsuccessful original/rewritten execution, timeout, unsupported type/statement, comparison error, or unresolved ordering difference |

`equivalence_reason` explains the verdict. `equivalence_scope` is
`loaded_test_data`, and `equivalence_checked_utc` identifies finished checks.
Pending entries explicitly say `Comparison pending`; they are not passes.
`optimization_verified` remains false and no rows are silently discarded.

Equivalence on this dataset is **not a proof for all databases**. Empty result
sets may conceal logical differences. Volatile SQL functions and floating-point
evaluation order can cause observed mismatches. EXPLAIN outputs are not compared
as SELECT results. Types that lose information in Python conversion, including
nanosecond timestamps, tagged UNION values and unsupported values, remain
`not_verified` instead of being accepted after lossy conversion.

The comparison has a 300-second case bound. Rewritten SQL also obeys the same 4x
execution-only rule; serialization and SQLite bookkeeping are outside that SQL
clock. A comparison that cannot finish receives `not_verified` with a reason.

## Run and resume

```sh
uv run scripts/retry_failed_rewrites.py
uv run scripts/verify_rewrite_results.py
```

The second command waits for the retry benchmark to complete before it starts
SQL comparisons. A repeat invocation resumes from the local journal. A manifest
of indices, input/candidate SQL hashes and benchmark statuses guards against
reusing verdicts for different SQL. Worker and comparator hashes are pinned.
An explicit `--upgrade-runner` can archive a scheduling/export-only revision;
it cannot silently change comparator or worker hashes. SIGINT/SIGTERM finishes
the current bounded check and saves its checkpoint before stopping.

## Checks performed

The 48-test suite covers existing runner behavior, actual timer interruption in
a spawned worker, identical randomized fixture reuse, NULLs, duplicate counts,
multiple result sets, schema differences, outer versus window ordering,
unsupported nanosecond types, and canonical value encoding. Live comparison has
already produced both `equivalent` and `different` verdicts. Its timestamped
summary gives current counts and records whether the full pass has finished.

## Publication

The user requested a push immediately and another when verification finishes.
`publish_final_results.py` waits for the verification summary to say `complete`,
validates all 6,369 indices, the pinned SQL manifest, the combined CSV checksum,
and agreement between compact and combined verdicts, then commits and pushes
only the explicit result-artifact allowlist. It refuses to commit unrelated
staged changes or push after a branch/remote change. It verifies remote `main`
matches the resulting commit. Local audit state is saved under
`results/final-results-publish/status.json`; a failure is recorded as
`needs_attention`, not reported as a successful push.
