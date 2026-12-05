# Manual rewrite passes over v6 silver

Goal: move v6 **silver** training queries into **golden** by writing faster,
exactly equivalent rewrites by hand (a person or a coding agent such as Claude
Code). No LLM API is called; the rewrites are written in the session.

## Rule (same as the v4/v5/v6 golden rule)

A rewrite qualifies only if:

1. it returns **exactly** the same results as the original on the benchmark
   fixture: same column names, order and types, same rows with duplicates, and the
   same row order where the original has an outer `ORDER BY`
   (`result_equivalence.compare_results`);
2. its paired speedup is **above 1.1x in two independent timing rounds**
   (one warm-up each, then 5 alternating original/rewrite executions, medians,
   each round in a fresh worker process);
3. it uses **at most 3 tries per query**. The tools enforce this from the shared
   journal, so the limit holds across people and machines.

Before a query's first try, the original is compared with itself. If its own
output differs between runs (`nondeterministic`), its row order is unstable
(`not_verifiable`) or it returns no rows (`empty_result`), no rewrite can be
verified: it is skipped and **no try is used**.

Write rewrites that are equivalent on **any** data, not only the fixture. Do not
assume keys are unique (the databases declare none), keep NULL behaviour and
duplicate counts, and keep output types (cast `SUM` of counts back to `BIGINT`
where the original used `COUNT`).

## Files

| Path | Purpose |
| --- | --- |
| `scripts/manual_pass_harness.py` | Shared measurement code (equivalence, paired timing, precheck, journal) |
| `scripts/record_manual_rewrite.py` | Measure one rewrite and journal it |
| `scripts/manual_pass_worker.py` | Background worker: serialized measurements and prechecks |
| `scripts/manual_pass_queue.py` | `candidates`, `status`, `show`, `skip` helpers |
| `scripts/merge_manual_promotions.py` | Move qualified queries from silver to golden |
| `benchmarks/manual_passes/attempts.jsonl` | Every try (SQL, reasoning, measurements). **Commit it.** |
| `benchmarks/manual_passes/precheck.jsonl` | Cached original-vs-itself verdicts |
| `benchmarks/manual_passes/skipped.jsonl` | Queries reviewed and passed on, with reasons |
| `benchmarks/manual_passes/batches/` | Named query batches to work through (see below) |

Pull before starting and commit these three state files when you stop, so the
next person (or agent) continues the same journal.

## Workflow

Requirements: `uv`, and the local benchmark databases under `benchmarks/*/data/`
(see `benchmarks/DATA.md`). The runner works on macOS, Linux and Windows.

```sh
Q=/tmp/manual-pass-queue          # any scratch directory, not committed
uv run scripts/manual_pass_queue.py candidates --queue $Q     # prioritized precheck list
uv run scripts/manual_pass_worker.py --queue $Q &             # keep running in the background (12GB DuckDB cap by default)
uv run scripts/manual_pass_queue.py status --queue $Q         # what is ready to write
uv run scripts/manual_pass_queue.py show 3671                 # read a query (and earlier tries)
```

For each query listed as ready:

1. Read it and decide. If no safe, meaningfully faster rewrite exists, record it:
   `uv run scripts/manual_pass_queue.py skip <index> "<reason>"` (no try used).
2. Otherwise write the full rewritten SQL to `$Q/<index>.sql`, then the reasoning
   (why it is equivalent and faster) to `$Q/<index>.txt`. **Write the .txt last**:
   the worker starts a job only when both files exist.
3. Watch `$Q/worker.log` for `MEASURE [<index>] pass N: <status> ...`.
   `qualified` means done. Otherwise you may try again (up to 3 tries) with a
   different idea; `show` lists earlier tries.

Only the worker should run DuckDB while it is measuring; avoid other heavy work on
the machine. `touch $Q/STOP` stops it after the current job. To measure a single
rewrite without the worker:
`uv run scripts/record_manual_rewrite.py --index <i> --sql-file r.sql --reasoning "..."`.

When a batch is done, merge and commit:

```sh
python scripts/merge_manual_promotions.py --source claude-code-manual-<yyyy-mm-dd>
git add benchmarks/splits/v6 benchmarks/manual_passes
```

The merge skips queries already promoted, writes LF-only files, updates
`golden`/`silver` (`.jsonl`, `.indices.json`), README counts and `summary.json`
(counts, checksums and a `golden_additions` entry), and copies the new attempts to
`benchmarks/splits/v6/golden_additions_<source>.jsonl`. Check that golden and
silver still partition `train.jsonl` (the script verifies this).

## Assigned batches

Named batches live in `benchmarks/manual_passes/batches/<name>.jsonl` (one query
per line with its baseline runtime). Load one into a queue instead of running
`candidates`; already prechecked, attempted or skipped queries are left out:

```sh
uv run scripts/manual_pass_queue.py batch <name> --queue $Q
```

### `slow_over_5s` (97 queries)

Every v6 silver query that was not yet examined and whose original took more than
5 s in the baseline run (`execution_profiled_fair.csv`): 5.1-77 s, median 11.5 s;
46 on JOB, 37 on StackOverflow, 12 in-memory DuckDB benchmarks, 2 on TPC-H. It
excludes queries with empty or failed baselines and SQL that is time-dependent or
uses unordered string aggregation. Ordered fastest first.

Slow queries need longer worker timeouts. A timing round runs the query 12 times
(two warm-ups plus five paired runs), so a 77 s query needs about 15 minutes per
round and a try takes up to ~40 minutes:

```sh
uv run scripts/manual_pass_queue.py batch slow_over_5s --queue $Q
uv run scripts/manual_pass_worker.py --queue $Q --precheck-timeout 600 --equivalence-timeout 600 --timing-timeout 1200
```

Expect roughly 5-8 hours of machine time for the batch. Slow queries are often the
fan-out kind (pattern 1 below), which gave the largest speedups so far. Measure
on a machine that will not sleep, and do not run other heavy work meanwhile.

### `no_baseline`, `large_output_over_20k_rows`, `fast_under_30ms` (done)

The other three groups of unexamined silver (1,425 queries) were worked through on
2026-12-05: 19 promotions from 34 attempted queries. Every query in them has an
attempt, a precheck failure or a skip with a reason in `skipped.jsonl`. Many skips
were decided by shape rather than by reading each query, and their reasons start
with `triaged by shape` / `triaged by evidence`:

- originals under 10 ms (any dataset), scale-0.01 TPC-H/TPC-DS under 30 ms and
  StackOverflow under 15 ms: rewrites at this size measured 0.95-1.04x because
  noise and fixed overheads dominate;
- large outputs (over 20K rows) without a costly multi-join aggregation: fetching
  rows dominates, so comparable rewrites measured 1.0-1.2x; most also failed the
  precheck on unstable row order.

Lessons: the wins in these groups were exact micro-benchmark tricks (filter before
`UNNEST`, round-trip functions, monotone `MIN`/`MAX`, removing per-row work) and
StackOverflow queries around 30 ms with fan-out or newest-N patterns.

## Memory

Some micro-benchmark queries can grow to tens of GB. The worker and
`record_manual_rewrite.py` cap DuckDB at `--memory-limit 12GB` per query by
default (`none` for unlimited, the original benchmark setting); a capped query
spills or fails instead of exhausting the machine. The cap applies equally to the
original and the rewrite. Lower it on smaller machines.

## Rewrite patterns that worked

**1. Fan-out joins (most wins, often 10x-50x).** Several one-to-many tables are
joined to the same key and then aggregated, e.g. `Users LEFT JOIN Posts LEFT JOIN
Votes LEFT JOIN Badges ... GROUP BY user`. The joins multiply rows before
counting. Pre-aggregate each side per key, then rebuild the original numbers
exactly from row multiplicities. A LEFT JOIN with no match contributes one NULL
row, so a side's multiplicity is `GREATEST(COALESCE(n, 0), 1)`:

- `SUM(x)` from side A = (A's sum) × (multiplicity of every other side)
- `COUNT(a.Id)` = (A's non-null count) × (other multiplicities); cast to `BIGINT`
- `COUNT(DISTINCT a.Id)` = computed on side A alone (or with a separate join when
  the distinct set spans several keys)
- `AVG(x)` over the multiplied rows = weighted sum / weighted non-null count,
  divided as `CAST(num AS DOUBLE) / CAST(den AS DOUBLE)`. This matches DuckDB's
  integer AVG bit for bit. For `DECIMAL(p,2)` AVG use
  `CAST(CAST(SUM(x*m)*100 AS HUGEINT) AS DOUBLE) / (CAST(SUM(m) AS DOUBLE)*100.0)`.
- When the grouping key can merge several base rows (duplicate ids), sum the
  per-row contributions in the outer `GROUP BY`, and take `MAX` of per-key
  distinct counts.

This only pays off when **two or more** one-to-many sides multiply. With a single
one (e.g. users x posts) DuckDB is already fast and the rewrite gave ~1.0x.

**2. Top-N computed from a cheap ranking.** When only the top N rows survive and
the ranking key does not depend on the expensive part, rank first and compute the
expensive columns only for the survivors. Examples: reputation top 10 ranked from
`Users` alone, then stats re-joined for those users (re-join every Users row of a
group with `IS NOT DISTINCT FROM` so duplicate rows still multiply); correlated
subqueries evaluated after the `LIMIT`; tag unnesting only for the final 10 posts.

**3. Newest-N bound.** For `... GROUP BY <key including CreationDate> ORDER BY
CreationDate DESC LIMIT N`, every surviving group has a date at least the N-th
largest distinct non-null date among qualifying rows. Filter to that bound before
joining and grouping; apply no filter when fewer than N such dates exist.

**4. Restrict grouped CTEs to the ids they are joined on.** A CTE grouped by key K
and only joined to a small set of K values can be filtered to those values first.

**5. Micro-benchmark specifics.** Replace an inequality/NL join by an equi-join
plus a `CASE` in the aggregate; add a cheap necessary filter before an expensive
one (`x < 1.0001e-6 AND sqrt(x) < 0.001`); deduplicate once for several
`DISTINCT` aggregates. When the output expression changes, alias it to the
original auto-generated column name (get it by running the original on a tiny
copy of the tables).

## Pitfalls seen

- **Ties.** If the outer `ORDER BY` does not fully order the rows, or a `LIMIT`
  cuts through tied rows, a different plan returns a different (equally valid)
  order or subset, and the exact checker reports `not_verified`/`not_equivalent`.
  The precheck cannot detect this because it reruns the same plan. Prefer queries
  with no final `ORDER BY` or a fully determining one. Example: "newest 10 rows of
  posts LEFT JOIN comments" picks an arbitrary 10 comments of the newest post.
- **Column names and types** are compared. Unaliased expressions are named after
  their text, and `SUM` of integers is `HUGEINT` where `COUNT` is `BIGINT`.
- **Floating-point sums** depend on summation order; avoid rewrites that reorder a
  `DOUBLE` sum unless the order is fixed.
- **Already-adjusted SQL.** Split SQL already contains the DuckDB compatibility
  edits; the harness runs it as is.
- **Machines sleep.** A laptop that sleeps pauses the worker (on Windows the
  worker blocks idle sleep, not lid-close sleep). Speedups measured on different
  machines are not directly comparable; record where you measured.

## History

- `claude-code-manual-2026-12-05`: 16 promotions (21 queries attempted).
- `claude-code-manual-2026-12-05-overnight`: 50 promotions (76 queries attempted,
  ~290 prechecked, 97 reviewed and skipped with reasons).
- `claude-code-manual-2026-12-05-batch3`: 19 promotions (34 queries attempted)
  from the `no_baseline`, `large_output_over_20k_rows` and `fast_under_30ms` batches.

The batches were applied to a copy of v4, published as `benchmarks/splits/v5`
(v4 itself is unchanged). `benchmarks/splits/v6` is v5 without 13 training rows
that duplicate or closely vary a test query (two of them golden; none from the
manual passes); see `benchmarks/splits/v6/removed_for_test_contamination.jsonl`.
New merges go into v6; run `python scripts/check_test_contamination.py --split v6`
after each merge. Details for each batch are in
`benchmarks/splits/v6/summary.json` (`golden_additions`)
and the matching `golden_additions_*.jsonl` files.
