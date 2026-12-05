---
name: manual-sql-passes
description: Hand-write faster, exactly equivalent rewrites for v5 silver SQL queries and promote the ones that reach >1.1x in two timing rounds to golden (max 3 tries per query, no LLM API). Use when asked to do manual passes, rewrite silver queries, find speedups for silver, or continue the golden/silver promotion work.
---

# Manual rewrite passes (v5 silver -> golden)

Read `benchmarks/MANUAL_PASSES.md` first. It has the rule, the tools, the
rewrite patterns that worked and the pitfalls. Summary of how to run it:

1. `git pull`, then check that the benchmark databases exist under
   `benchmarks/*/data/` (see `benchmarks/DATA.md`). Use `uv run` for every script.
2. Pick a scratch queue directory outside the repo (e.g. your session scratchpad).
   Build the precheck list and start the single worker in the background:
   - `uv run scripts/manual_pass_queue.py candidates --queue <Q>`
     (or, for an assigned batch: `uv run scripts/manual_pass_queue.py batch <name> --queue <Q>`;
     the `slow_over_5s` batch also needs `--precheck-timeout 600 --equivalence-timeout 600
     --timing-timeout 1200` on the worker, see MANUAL_PASSES.md "Assigned batches")
   - `uv run scripts/manual_pass_worker.py --queue <Q>` (background; the only
     process that runs DuckDB while it is measuring)
3. Loop:
   - `uv run scripts/manual_pass_queue.py status --queue <Q>` lists queries whose
     originals passed the precheck and are ready to write.
   - `uv run scripts/manual_pass_queue.py show <index ...>` prints the SQL, the
     fixture and earlier tries.
   - For each query, either write the full rewrite to `<Q>/<index>.sql` and then
     the reasoning to `<Q>/<index>.txt` (the .txt last), or record a skip with
     `uv run scripts/manual_pass_queue.py skip <index> "<reason>"`.
   - Follow `<Q>/worker.log` (`MEASURE` lines) with a monitor rather than polling.
     Retry a failed query with a different idea only if it has tries left (max 3;
     the tool refuses a 4th).
4. To finish: `touch <Q>/STOP`, then run
   `python scripts/merge_manual_promotions.py --source claude-code-manual-<yyyy-mm-dd>`,
   check its output (golden/silver still partition train, checksums updated), and
   commit `benchmarks/splits/v5` and `benchmarks/manual_passes` together.
   Never modify `benchmarks/splits/v4` (published, frozen).
   Commit or push only when the user asks.

Rules that matter:

- Rewrites must be equivalent on any data. Don't assume unique keys; keep NULL
  semantics, duplicates, column names and types (alias changed expressions to the
  original auto-generated name; cast count sums back to BIGINT).
- Prefer queries whose final ORDER BY fully orders the output, or that have none.
  Ties cut by LIMIT or unordered output make a different plan fail the exact check.
- The biggest wins come from fan-out joins (two or more one-to-many sides joined to
  the same key, then aggregated). Pre-aggregate each side and rebuild the original
  aggregates from row multiplicities. A single one-to-many join rarely improves.
- Report results faithfully: say how many queries were prechecked, attempted,
  qualified and skipped, and note where timings were measured.
