# Partner GRPO v2: local DuckDB test evaluation

The partner's raw results were fetched from `origin/grpo3-colab` at merge commit
`63ae337` (archive added by `1819aa8`). The archive is
`benchmarks/qwen35_9b_colab_grpo3_v2_outputs.zip`, SHA-256:

`753807dd852b33f0501ff1be33b594c4fbdad0d83282610bd2f86930b5eb9c54`

The ZIP CRC check passed. All 1,114 response files were checked against their
request/input hashes and the training receipt's adapter hash. All 1,102 generated
candidates also passed their SQL checksum. The other 12 responses are invalid
model outputs. These requests cover 1,121 test cases because seven prompts repeat.
The archive contains generated SQL, responses, prompts, training/reward/completion
logs and receipts. It does **not** contain adapter weights; none are needed to
execute the already-generated SQL.

## Local files and code isolation

Raw files were extracted without overwriting different existing content into:

`benchmarks/results/colab-cli-grpo3-v2/downloaded-outputs/`

The active GRPO code now describes a different v3 EXPLAIN-ANALYZE experiment.
Therefore v2 is imported and evaluated using an isolated checkout of **1819aa8**
at `/private/tmp/sql-grpo-v2-evaluation`. Existing local database directories and
`benchmarks/results` are shared through symlinks. The user's current branch,
local modifications, frozen splits and original model outputs are preserved.

The v2 importer verified provenance and reconstructed local execution tasks in:

`benchmarks/results/qwen35-9b-colab-nf4-grpo3-v2-test-v1/`

## Execution and correctness

Run on the **same Mac** used for the original baselines, with DuckDB **1.4.3**.
No model generation, cloud GPU, inference endpoint or AWS request is required.

```bash
# From the v2 checkout, after raw archive extraction:
uv run --with duckdb==1.4.3 --with boto3 --with 'botocore[crt]' --with tokenizers \
  python scripts/colab_grpo.py import \
  --source benchmarks/results/colab-cli-grpo3-v2/downloaded-outputs
uv run scripts/benchmark_stored_heldout.py --grpo --no-push \
  --work-dir benchmarks/results/qwen35-9b-colab-nf4-grpo3-v2-test-v1
```

The existing pipeline carries original timings from `execution_profiled_fair.csv`
when source hashes match, measuring supplemental originals where needed. It runs
one benchmark worker at a time with the existing fixture setup and profiler.
Rewrites have a 4× original-execution cutoff where a successful baseline exists;
otherwise the existing 300-second first pass and 3,600-second deferred retry apply.
CPU, wall/execution time, RSS, DuckDB memory, temporary storage and available disk
I/O counters are retained using the established benchmark format.

After timings, original and candidate outputs are compared on the loaded test
data, preserving duplicate multiplicity, output schema and specified ordering.
Equivalence has the existing 300-second per-case limit and rewrite execution
cutoff. A matching result is empirical evidence on this data, not a proof for
all possible databases. Failed/inconclusive checks remain explicitly labeled.

Per-query speedup is `original_execution_ms / rewritten_execution_ms`.
Time reduction is `100 * (original_ms - rewritten_ms) / original_ms`.
Aggregate speedups include only successful, verified-equivalent pairs. The
summary reports geometric mean, median and ratio of total times, and separate
ID/OOD summaries. Copies remain in the population; small timing differences on
unchanged queries are measurement noise. Results are single observed timings,
not a repeated paired trial, and exclude LLM generation/training time.

## Results and progress

The local supervisor copies CSV/JSON artifacts into the main workspace while
retaining raw diagnostics under `benchmarks/results`. Progress/logs:

- `benchmarks/results/colab-cli-grpo3-v2/local_evaluation.json`
- `benchmarks/results/colab-cli-grpo3-v2/local_evaluation.log`
- `benchmarks/qwen35_9b_colab_grpo3_v2_benchmark.status.json`

Final files use prefix `benchmarks/qwen35_9b_colab_grpo3_v2`:
`_rewrites.csv`, `_baseline.csv`, `_equivalence.csv`, `_timing_comparison.csv`,
`_timing_comparison.summary.json`, and `_vs_zero_shot.csv`/summary.

Evaluation was started on 2026-11-30. Use the progress receipt to distinguish a
running/partial export from completed timings and equivalence checks. No speedup
is claimed until those stages have finished.

A supplementary `scripts/report_grpo_v2_evaluation.py` report separates textual
copies from changed SQL (ignoring whitespace, comments, unquoted identifier case
and trailing semicolons; literals remain unchanged). It is not an AST/plan test.
It also calculates an explicitly hypothetical original-fallback policy: for
every unsuccessful or unverified rewrite, retain the successful original's
runtime. That policy statistic includes no generation/verification overhead and
is not a separately measured deployment. The report refuses to run without a
completed benchmark/equivalence receipt.

A second hypothetical copy-neutral fallback calculation assigns exactly 1× to
textual copies, as well as retaining originals for failed/unverified rewrites.
This prevents different cache/run conditions on unchanged queries from being
credited as model optimization. Measured per-query timings remain unmodified.

## Exact unchanged-query identity shortcut

During correctness checks, query 1331 returned 15,414,559 rows even though
its rewrite was byte-identical to the original apart from outer whitespace.
The verifier was upgraded to prove **query semantic identity** for successful
original/rewrite pairs with exactly matching SQL after `.strip()`. It does not
normalize literals, aliases, comments, case or plans, and it requires successful
execution of both queries in the already-completed timing pass. These rows record
`equivalence_method=byte_identical_sql_ignoring_outer_whitespace` and
`equivalence_scope=identical_sql_semantics`. This is not a claim that two separate
nondeterministic executions would produce identical random samples.

Changed SQL retains the full SQLite multiset/schema/order output comparison.
Earlier execution-comparison evidence is retained in diagnostics and the journal;
identity annotations preserve previous execution statuses/reasons where present.
The correctness journal was resumed with `--upgrade-runner`, which archives the
old runner metadata. All 1,121 timing-attempt records were retained without
rerunning or modifying the SQL. Two targeted tests check that the identity proof
never accepts changed literals, aliases or unsuccessful executions.

The timing-comparison CSV also carries `equivalence_method` and
`equivalence_scope` so identity proofs are distinguishable from output checks.
A resume reordered the benchmark CSV from grouped-request order to index order;
before migrating the ordering-only manifest hash, the old order was rebuilt from
the immutable timing journal and its signature was checked against the old
manifest. Every per-case SQL hash, candidate hash and status was unchanged. The
proof is saved in `equivalence/history/row_order_migration.json`.

The reproducible evaluation code (v2 experiment constants, unchanged-query
identity check and method-labeled timing export) is pushed on branch
`grpo-v2-evaluation`, commit `08228ca`. Use that branch for the commands above.
The original training/generation code and raw archive are still traceable to
`1819aa8`; no model outputs or measured timings were changed by the verifier
upgrade.

## Completed results (2026-11-30)

All **1,121** test cases completed timing and correctness classification.
Execution: 1,023 successful, 80 execution/fixture errors, 12 invalid model
outputs and 6 four-times-baseline cutoffs. Equivalence: **951 accepted**,
**62 observed output mismatches**, **108 unverified/ineligible**. Of the accepted
cases, 699 use exact SQL identity and 252 use full output comparison.

Textual classification (including seven duplicate test cases) found **823 copies
or formatting-only changes**, **286 changed SQL cases**, and **12 missing usable
outputs**. This is broader than the partner's rough text comparison because the
tokenizer-based classification also ignores unquoted identifier/keyword case and
trailing semicolons. It is a heuristic, not a semantic/plan proof. Five observed
output mismatches occur in that formatting-only group; time-sensitive expressions,
floating-point accumulation and nondeterministic tie ordering can affect strict
execution-result comparisons. Those observations remain in the CSV.

| Measurement | Speedup | Scope |
| --- | ---: | --- |
| Stored-baseline geometric mean | 0.784× | 951 accepted pairs |
| Stored-baseline ratio of total times | 1.078× | Same pairs; strongly affected by unchanged-query timing drift |
| Stored-baseline changed-SQL geometric mean | 0.812× | 169 accepted changed cases |
| Paired geometric mean | 1.028× | 168 accepted changed native cases |
| Paired median | 1.010× | Same paired cases |
| Paired ratio of total median times | 0.980× | Same paired cases |

A speedup below 1 means slower. The paired run is **essentially flat**, with
combined median runtime **2.1% slower**.
The small geometric-mean improvement does not establish an overall workload
speedup or statistical significance. The initial 1.078× total-time ratio should
not be credited to model optimization: unchanged query 1618 alone varied from
301.5 seconds in the stored baseline to 203.3 seconds when rerun.

The hypothetical copy-neutral fallback policy over the 1,082 successful
originals gives **0.9984×**.
It assigns unchanged/failed/unverified cases the original runtime, and is a
calculation rather than a separately timed deployment.

### Repeated paired validation

To reduce historical-run bias, `scripts/paired_grpo_v2_timings.py` remeasured
**168 of 169 accepted changed cases** using native database files; one fixture
case was excluded. Each case runs in one isolated existing benchmark worker with
the same resource settings, without profiler overhead: one warm-up each, then
five alternating original/rewrite executions. Per-query medians and all samples
are saved in `_paired_changed_native.csv` and `.jsonl`. Every paired case
completed successfully, and all exported medians and speedup formulas were
recomputed and checked. These are changed-query measurements, not all-test-set
speedups. The native database files and input manifest are the same as the full
evaluation.

The main `_rewrites.csv` retains runtime, CPU, RSS/memory and disk I/O fields;
DuckDB peak buffer memory is present for all 1,023 successful executions. The
`_evaluation.summary.json` collects the historical, changed-only, fallback and
paired summaries with source hashes. `_vs_zero_shot` remains an exploratory
comparison of separate historical runs, not a significance claim.
