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
