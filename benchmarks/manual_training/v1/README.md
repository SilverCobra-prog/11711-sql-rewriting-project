# Individual manual training-query rewrites

All **4,176 v3 training queries** have an individually authored review:
**2,457 candidate rewrites** and **1,719 no-safe-candidate decisions**.
The measurement pass is still running. Validation and test data are outside this
review. No training queries have been removed.
**See `coverage.json` for actual measured and pending counts and
`multi_pass_status.json` for completion of the requested three-pass run.** The completed manual review must
not be described as completed benchmarking.

## Up to three total manual passes

The initial review counts as pass one. `pass_policy.json` now requests at most
three total passes, with new individually authored SQL/rationales for unsuccessful
queries. A query stops as soon as an attempt passes exact result checks and both
strict >1.1x timing rounds. Failed equivalence, errors, timeouts and no-candidate
decisions remain unknown outcomes and are eligible for another individual review.
Syntax/scope corrections to the same proposal remain separate audited retries
within that pass.

`multi_pass_inputs/pass-N/shard-K.jsonl` contains eligible original SQL, prior
proposals and their actual outcomes. Three reviewer agents own disjoint query
indices modulo three. They publish immutable chunks in
`passes/pass-N/agent_reviews/`; the scheduler validates source and predecessor
checksums and rejects resubmitted original/prior SQL. Pass three becomes eligible
only after an unsuccessful terminal pass two. The scheduler exports new tasks as
prior measurements arrive; it does not author SQL or assign optimality labels.

All timings remain serial under the shared `queue.lock` and use the unchanged
frozen benchmark protocol. The multi-pass worker waits for initial measurements
and staged corrections to finish before it benchmarks later passes. Full
`coverage_complete` requires a confirmed winner or all three terminal passes for
every query. Exhausting three passes is not proof of optimality.

Each record in `reviews.jsonl` was individually written by the assistant with a
query-specific rationale and the checksum of its original SQL. A candidate is
stored explicitly, or the review records `no_safe_candidate_identified`.
The latter means no candidate was identified in this review, not a proof that
the query is optimal. The ledger is not generated from a generic rewrite rule
engine or inferred from held-out benchmark performance.

## Measurement protocol

- DuckDB **1.4.3**, optimizer **enabled**, two CPU threads, 4 GB memory and a
  10 GB spill limit. Each case has a 120-second whole-case deadline by default.
- Original and candidate execute against the **same loaded fixture/database**.
  Existing fixture setup/localization code is reused; its TPC-H/TPC-DS fixture
  scale policy remains 0.01. Fixture generation is outside measured timings.
- Exact output checking includes column names/types, all result sets, duplicate
  multiplicity, NULLs and specified outer ordering. It uses the existing
  lossless disk-backed comparison; unsupported representations and errors remain
  unverified. ORDER BY ties and unordered string/list aggregates can cause
  conservative false negatives.
- Each candidate that passes has one warm-up per side and **seven alternating
  paired executions**, with medians of execution and complete result draining.
  If original median / candidate median is **strictly greater than 1.1**, repeat
  the entire timing round and require the confirmation speedup also to exceed
  1.1. Unchanged SQL cannot qualify as a win.
- Exact equality on one loaded database is evidence, not a universal semantic
  proof. Query-specific reasoning is recorded separately. Gains are not claimed
  to hold across dataset sizes, hardware or DuckDB versions.

Memory limits, timeouts, missing files, unsupported syntax, failed equivalence
and no candidate are separate from evidence that a rewrite improves execution.
No such outcome justifies labeling a query permanently unoptimizable. Candidate
success rate in early, deliberately promising batches is not representative of
the whole training corpus.

## Files

- `reviews.jsonl`: original checksums, decisions, explicit candidates and reasons.
- `measurements.jsonl`: append-only per-query equivalence and paired timings.
- `protocol.json`: frozen settings and implementation hashes; a changed protocol
  requires a fresh output directory.
- `query_review.csv`: **every training query**, including pending manual reviews.
- `verified_improvements.jsonl`: only candidates passing correctness and both
  strict 1.1x timing thresholds.
- `coverage.json`: reviewed, unreviewed, measured and successful counts.
- `summary.json`: checkpoint summary from the latest benchmark invocation.
- `retry_requests.json`: checksum-pinned corrected candidates, evaluated as new
  attempts without modifying the original published reviews or measurements.
- `retries/`: separate correction ledgers and measurements under the same frozen
  protocol. The report retains a previous confirmed winner if a retry is worse.
- `run_status.json`: state of the initial-pass/correction finalizer only.
- `multi_pass_status.json`: state of the three-pass scheduler.
- `passes/pass-N/`: separate immutable review/measurement ledgers for each pass.
- `finalizer.log`: serial queue completion and corrected-candidate retry output.
- `validation/` and non-ledger validation JSON files in `agent_reviews/`:
  empty-schema parser/binding and output-schema audits. These do not run queries
  or establish result equivalence.

## Resume

```sh
uv run scripts/benchmark_manual_training.py
python3 scripts/report_manual_training.py
uv run scripts/test_benchmark_manual_training.py
```

The active queue can be followed by the automatic finalizer:

```sh
uv run --with duckdb==1.4.3 scripts/finish_manual_training_review.py
uv run --with duckdb==1.4.3 scripts/run_manual_multi_pass.py --watch
```

It waits for the existing queue's exclusive `queue.lock`, then completes any
remaining initial evaluations and serially evaluates all pinned corrections.
It regenerates the report and marks `run_status.json` complete when the initial
pass and corrections are done. The multi-pass scheduler then evaluates later
individually authored passes and marks `multi_pass_status.json` complete when
the full three-pass policy is satisfied.
An unsuccessful or unsupported case is a terminal unknown, not a proven optimum.

The benchmark only executes explicitly reviewed candidates. It does **not**
invent reviews for pending queries. Add individual reviews to continue coverage;
completed measurements cannot silently be reused after a review changes.
