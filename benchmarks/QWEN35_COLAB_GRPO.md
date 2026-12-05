# Qwen3.5-9B GRPO (3 rewrites per prompt) A100 benchmark

**Next run:** original DuckDB `EXPLAIN ANALYZE` is added to the prompt, with reward v3
and all other modeling/training settings retained. See [GRPO_EXPLAIN_INPUT.md](GRPO_EXPLAIN_INPUT.md).
The v1/v2 results below are historical SQL-only runs.


**Current code: reward v3.** Following the latest user clarification, unchanged
SQL/plan scores 0, bad outputs score -2, and equivalent changed plans retain
`0.10 + 0.75 speed + 0.15 resources`. Active runs and artifacts use
`grpo3-v3` / `qwen35_9b_colab_grpo3_v3`; the v1/v2 measurements below are
historical and were not relabeled. To reproduce or evaluate the archived v2
run with its original semantics, use commit `f297be1`. The previously suggested
stronger copy penalty was not selected for v3.


This experiment trains LoRA adapters on Qwen3.5-9B with GRPO, sampling **three
candidate rewrites per training prompt**, then rewrites the frozen test set once
per query with the trained weights. The test pass, benchmarking and equivalence
checks are those of the zero-shot and three-shot runs, so results use the same
CSV format. Experiment identifiers: `qwen35-9b-colab-nf4-grpo3-test-v1` (reward v1)
and `qwen35-9b-colab-nf4-grpo3-v2-test-v1` (reward v2, current in `grpo_common.py`).

**Status:** the reward-v2 run finished training and the test pass on an A100
(November 28); its outputs await local evaluation. Reward v1 produced no
publishable test results. See [Runs so far](#runs-so-far).

## Runs so far

All runs used 50 GRPO updates (4 prompts × 3 rewrites, 600 scored training
completions, 200 distinct training prompts) on a Colab A100, with the frozen
training tasks only. Every run's leakage check found **0 overlap** with the
1,121 test rows by query index, exact SQL hash and recomputed family
fingerprint.

### Reward v1 vs v2

| Outcome | v1 | v2 |
| --- | --- | --- |
| unparsed, cut off, invalid, not equivalent, timeout | −1 | −1 |
| same AST as the input (a copy, or whitespace/alias-only edits) | 0 | **−0.2** |
| real edit that DuckDB plans identically | 0 | **−0.05** |
| equivalent with a different plan | 0.10 + 0.75·speed + 0.15·resources | 0.75·speed + 0.15·resources, **+0.10 only with a measured benefit** (speed beyond ±10%, or resource term ≥ 0.1) |

v2 exists because v1 training collapsed into copying the input: a copy scored
0, safely above the −1 most real attempts received. v2 is configured by
`REWARD_SETTINGS` in [scripts/grpo_common.py](../scripts/grpo_common.py); the
`duckrl.env.Config` defaults still give v1, so other duckrl users are unaffected.

### Run 1: reward v1 (November 26–27)

- 50 updates in 101 min. Adapter SHA-256 `08ecdfe7…`.
- **Results unusable:** the VM disappeared after 1,013 of 1,114 test prompts,
  and the adapter was only on the VM, so the test pass cannot be completed with
  the same weights. The controller now downloads the adapter as soon as training ends.
- A second v1 run was stopped by the user during training so the reward could be revised.
- Local copies: `benchmarks/results/colab-cli-a100-grpo/failed-run-1/`
  (training receipt, completion log, the 1,013 partial responses).

### Run 2: reward v2 (November 27–28)

Two attempts failed before the successful one:

1. **L4, lost at update 14.** The CLI's output stream dropped, training kept
   running, and Colab reclaimed the VM about 10 minutes later. Every stream drop
   so far was followed by VM loss within 10–40 minutes; keeping the controlling
   laptop awake and online avoided it in the successful attempt.
2. **L4, crashed at update 6.** A generated rewrite returned a LIST column and
   the training equivalence check (`env.compare`) could not hash it. Fixed by
   normalizing LIST/STRUCT/MAP values to tagged tuples (regression test in
   `scripts/test_colab_grpo.py`).
3. **A100, completed.** 50 updates in 106 min, then merge and the test pass:
   1,114 prompts, 1,102 rewrites generated, 12 without usable SQL. Adapter
   SHA-256 `dd89a8ee…`, 1,121 test cases → status `awaiting_local_evaluation`.
   About 21 Colab compute units.

This run used `verify_timeout_s=20` for training equivalence checks. The
branch now uses `verify_timeout_s=None` and no completion-length term (see
[GRPO_A100_RUN_2026_11_27.md](GRPO_A100_RUN_2026_11_27.md)); account for that
when comparing against a rerun.

Local copies: `benchmarks/results/colab-cli-grpo3-v2/` (`grpo-adapter.zip`,
`downloaded-outputs/` with responses, training receipt and `completion_log.jsonl`),
the failed attempts in `colab-cli-grpo3-v2-failed-run-{1,2}/`, and
`benchmarks/qwen35_9b_colab_grpo3_v2.status.json`.

### What training did

Share of the 120 training completions in each block of 10 updates (%):

| Updates | Run | Copies | Same plan | Changed plan, equivalent | Invalid | Not equivalent | Unparsed/cut off | Mean reward |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1–10 | v1 | 12 | 3 | 15 | 33 | 18 | 18 | −0.69 |
| 1–10 | v2 | 16 | 7 | 12 | 25 | 21 | 19 | −0.69 |
| 21–30 | v1 | 32 | 8 | 7 | 17 | 26 | 11 | −0.53 |
| 21–30 | v2 | 26 | 7 | 5 | 22 | 23 | 17 | −0.68 |
| 41–50 | v1 | 52 | 4 | 9 | 12 | 19 | 4 | −0.35 |
| 41–50 | v2 | 47 | 8 | 12 | 9 | 17 | 8 | −0.44 |

Over all 600 completions: copies 32% (v1) vs 27% (v2); equivalent plan changes
9% vs 11%. **The −0.2 penalty slowed copying but did not stop it**: by the last
block about half the completions copied the input again, and entropy fell to
about 0.04. With most real rewrites still scoring −1, a copy at −0.2 remains the
safest choice.

On the test set, a rough check (whitespace- and comment-insensitive text
comparison with the input, not the official evaluation) finds **69% copies**
for v2 (774 of 1,114) against 73% for run 1's partial pass (736 of 1,013). The
official equivalence and speedup numbers for v2 need the local evaluation below.

Historical suggestion (not used in current v3): a copy penalty around −0.5 to −0.7, still below the −1
for failures, and possibly a small reward for a correct plan change that is not
faster, so the model has a safe alternative to copying.

## Training data

[grpo/v1/train_tasks.jsonl](grpo/v1/train_tasks.jsonl) is frozen by
`scripts/prepare_grpo_tasks.py` from the 4,400-query training split only:
SQLStorm queries on the TPC-H and TPC-DS schemas (2,020 candidates), kept in
seeded hash order, one per leakage family. A task must be one SELECT that
returns at least one row on the SF 0.01 database within 5 s, with at most 700
SQL tokens so a full rewrite fits the 1,024-token completion cap. Empty-result
originals are excluded because any empty query would match them. **1,226 tasks**
remain (719 TPC-H, 507 TPC-DS); exclusion counts are in
[grpo/v1/manifest.json](grpo/v1/manifest.json). Disjointness from validation and
test is checked by query index, SQL hash and leakage family.

JOB, StackOverflow and DuckDB-fixture training queries are not used: their
databases (4.3 GB or per-query fixtures) are not reproducible on the VM, whereas
TPC-H/TPC-DS are regenerated there with DuckDB's own generators. A pilot needs
at most a few hundred prompts. Training-schema overlap with the OOD TPC-H/TPC-DS
test queries is the same source-level overlap documented for the split.

## Reward

`duckrl.env.score`, per task on its schema's databases built on the VM:

| Database | Data | Used for |
| --- | --- | --- |
| dev | SF 0.01 (same generator output as `tpch`/`tpcds` locally) | parse, first equivalence check |
| verify_a | SF 0.02 | equivalence on other data |
| verify_nulls / dups / sparse | SF 0.01 with NULLs, duplicate rows, 90% deletions | equivalence edge cases |
| timing | SF 0.1 | paired median-of-5 latency, profiler resources |

Completions are parsed with the test pass's own `extract_candidate`; a
completion cut off at the token cap scores −2. Then: invalid, non-equivalent on
any database, or timed-query execution timeout −2; unchanged AST or physical plan 0; otherwise
0.10 + 0.75·speed + 0.15·resources (see [duckrl/README.md](../duckrl/README.md)).
Historically, reward v1 had bad-output reward -1. Reward v2 penalized unchanged ASTs and plans and
pays the 0.10 only with a measured benefit (see [Reward v1 vs v2](#reward-v1-vs-v2)).
Completion length and time spent generating or verifying a candidate do not
reduce its reward. Equivalence verification has no time limit
(`verify_timeout_s=None`); SQL speedup/resource rewards and query-timing
deadlines remain. The embedded Colab notebook includes this reward policy.
Tasks whose original fails or takes over 10 s on the
timing database are skipped in frozen order. A local probe found a median
original latency of 33 ms at SF 0.1 (38% ≥ 50 ms), so many speed rewards sit
inside the ±10% neutral band; plan gating keeps unchanged plans at exactly 0.

## Training

- Prompt: the **zero-shot test instruction unchanged** (checked by test), thinking disabled.
- Base model loaded in NF4 (double quantization, bf16 compute); LoRA rank 16,
  alpha 32, all linear layers; TRL 1.18.2 `GRPOTrainer`, PEFT 0.21.3.
- `loss_type='grpo'`, `beta=0` (no reference model), `num_generations=3`,
  4 prompts × 3 rewrites = 12 completions per update, temperature 1.0,
  constant learning rate 1e-5, no vLLM during training.
- Default 50 updates with a 2.5 h wall-clock cap; the adapter at the cap is kept
  and the receipt records `optimizer_steps` and `stopped_by_wall_clock`.

## Test pass

The adapter is merged into the released checkpoint's shards (same tensor names,
layout and config; vision and MTP weights untouched), and the merged weights go
through the **unchanged vLLM NF4 path**: same pins, kernels, greedy decoding,
seed, 8,192-token cap, four-way batching and the released tokenizer. Prompts are
byte-identical to zero-shot; request keys add the adapter checksum so outputs of
the base model or another adapter cannot be mixed in. One attempt per unique
prompt, no repair.

## Running

```bash
uv run scripts/prepare_grpo_tasks.py                                   # already done; frozen
uvx --from google-colab-cli python scripts/run_colab_grpo.py --train-only --max-steps 5 --train-hours 0.5  # pilot
uvx --from google-colab-cli python scripts/run_colab_grpo.py --max-steps 50 --train-hours 2.5             # full
```

Both use existing Colab compute units on one A100 (`--gpu L4` also works; the
test pass on a non-A100 needs `--allow-non-a100-test-pass`). Outputs go to
`benchmarks/results/<WORK_NAME>/`, set in `grpo_common.py`
(`colab-cli-grpo3-v2` for reward v2). The pilot trains, downloads the adapter
and logs to `grpo-adapter.zip` there and releases the GPU, so step time and memory can be measured before a full run.
The full run continues to merge, the test pass and checkpoint monitoring, then
releases the GPU. Setup (30 min), training plus merge (cap + 1.5 h) and
generation (4 h) have separate limits.

**Local evaluation must run on the machine that measured the baselines.** The
benchmark carries baseline timings from `execution_profiled_fair.csv` (macOS
arm64), so rewritten SQL must be timed on that machine. The controller therefore
stops after downloading outputs unless `--evaluate` is passed. On that machine:

```bash
uv run --with duckdb==1.4.3 --with boto3 --with 'botocore[crt]' --with tokenizers \
  python scripts/colab_grpo.py import --source benchmarks/results/colab-cli-grpo3-v2/downloaded-outputs
uv run scripts/benchmark_stored_heldout.py --grpo --no-push \
  --work-dir benchmarks/results/qwen35-9b-colab-nf4-grpo3-v2-test-v1
```

The raw v2 outputs (not yet evaluated, no adapter weights) are in
[qwen35_9b_colab_grpo3_v2_outputs.zip](qwen35_9b_colab_grpo3_v2_outputs.zip).
Extract them from the repository root before importing:

```bash
unzip benchmarks/qwen35_9b_colab_grpo3_v2_outputs.zip -d benchmarks/results
```

This creates `benchmarks/results/colab-cli-grpo3-v2/downloaded-outputs/`.
The experiment, artifact prefix and folders come from `grpo_common.py`. Import
v2 with the commit that added this archive (or its parent, `f297be1`): code
configured for another experiment, such as v3, rejects the v2 receipt.

## Artifacts

`benchmarks/qwen35_9b_colab_grpo3_v2*` (reward v1 used `qwen35_9b_colab_grpo3*`), matching the three-shot set:

- `_rewrites.csv`: the zero-shot/three-shot columns plus `adapter_sha256`,
  `grpo_num_generations` and `grpo_optimizer_steps` (`shot_count` is 0).
- `_baseline.csv`, `_equivalence.csv`, `_timing_comparison.csv` and summary JSON files.
- `_vs_zero_shot.csv` and `.summary.json`: all 1,121 cases paired with zero-shot;
  speedups only where both are verified equivalent.
- `.status.json`: controller and monitor progress.

The training receipt (`grpo_training.json`: steps, time, versions, database and
adapter checksums), the training pool, per-step logs and per-batch reward
outcomes are in the run directory and the downloaded archive.

Sources: [controller](../scripts/run_colab_grpo.py),
[runtime setup](../scripts/colab_grpo_bootstrap.py),
[training, merge and protocol](../scripts/colab_grpo.py),
[shared constants](../scripts/grpo_common.py),
[task freezing](../scripts/prepare_grpo_tasks.py) and
[reward environment](../duckrl/duckrl/env.py).

Updated reward baseline: unchanged SQL/plan remains 0; invalid, incomplete,
incorrect and timed-out candidates receive -2. Other equivalent rewrites keep
the existing speed/resource score. A uniform subtraction of 1 is not used.

## Parallel correctness and optional vLLM rollouts (November 29)

The training reward parses all responses first, then verifies distinct
`(task_id, original SQL, candidate SQL)` tuples with two CPU worker threads.
DuckDB executes its C++ work concurrently on independent cursors. Equivalent
repeats share verification and the process-local scored-result cache. All
workers finish and the executor shuts down before the first paired latency
measurement or resource profile. A scoring-phase lock also prevents another
batch or direct `score` call from interleaving with this phase. Result order is
preserved, and an original-side verification error is rejected as unverifiable.
Verification still has no time limit. Performance measurements remain serial.

`--verification-workers` controls this pool (default 2; each DuckDB connection
keeps the existing two-thread setting). This is a batch barrier, not simply
a lock between timers while correctness work continues in the background.

Training generation can now opt into TRL's colocated vLLM backend with
`--vllm-rollouts`. It uses the same A100 as training, sleep mode, tensor
parallel size 1, a 4,096-token training context and 0.4 GPU-memory utilization
for the inference engine. The training model stays NF4/LoRA; the inference
model is loaded from the pinned local Hugging Face snapshot, rather than an
unpinned current revision. This feature remains opt-in until tested on GPU.

The separate compatibility probe is:

```bash
uvx --from google-colab-cli python scripts/run_colab_grpo.py \
  --vllm-rollouts --vllm-probe --verification-workers 2 \
  --train-only --max-steps 2 --train-hours 1 --run-label vllm-probe
```

It uses only training prompts, performs two actual optimizer updates, and
does not run or replace the frozen test pass. Operator logs and the downloaded
adapter archive go to `benchmarks/results/colab-cli-a100-grpo-vllm-probe/`.
Its status is `qwen35_9b_colab_grpo3_vllm_probe.status.json` in the training
checkout. The launch uses a supervising notebook cell waiting for the actual
detached compute process, so the training is both independently recoverable
after an output-stream failure and represented as executing work in the kernel.

The synchronization audit records optimizer step, LoRA policy checksum,
a sample checksum of inference parameters, and whether synchronization changes
the frozen NF4 base. It fails immediately if that base changes. A passing
probe also requires synchronization at two optimizer steps and observed changes
in both the policy and sampled inference weights. These checks establish
basic update propagation, not numerical identity of all inference/training
logits. An unsupported loader, failed update, memory error or unchanged sample
is reported as a failed/unconfirmed probe, never silently replaced by the slow
generation backend. The adapter archive includes the sync journal and probe
receipt. Full training is not marked vLLM-validated until the GPU probe passes.

CPU validation: six shared reward tests check reward values, completion-length
independence, unlimited verification, actual duplicate/mismatch handling,
parallel worker overlap and the verification/timing barrier. Sixteen Colab
protocol/reward tests passed before submission, and the launcher recovery test
was rechecked after adding supervision. The GPU probe was submitted separately;
CPU test success is not a claim of successful GPU training.

References: [TRL vLLM integration](https://huggingface.co/docs/trl/vllm_integration),
[pinned TRL 1.18.2 generation backend](https://github.com/huggingface/trl/blob/v1.18.2/trl/generation/vllm_generation.py).

Allocation retries now reuse an immutable ZIP created and syntax-validated before
provisioning. Both the extracted code and bootstrap come from that ZIP; merging
working-tree changes during a pending allocation cannot change retry code.

## Persistent A100 allocation retries

The user subsequently requested continued allocation retries until an A100 is
assigned. This operator command has no three-attempt limit:

```bash
uvx --from google-colab-cli python scripts/retry_colab_a100_probe.py
```

It retries only HTTP 503 allocation failures before any VM reports `READY`.
Backoff starts at two minutes, grows to ten minutes between requests, and adds
a small jitter. One local controller lock prevents duplicate launchers. The
validated source bundle is frozen once for the controller's lifetime. No
subscription or additional compute units are purchased, and unallocated
attempts do not hold a GPU.

After assignment, `nvidia-smi` must identify the requested A100 before the
worker starts. That confirmation and the allocation time are recorded in
`benchmarks/qwen35_9b_colab_grpo3_v3_a100_retry.status.json`; a shared-results
checkout mirrors it into the main workspace. The controller then runs exactly
one two-update compatibility probe. It does not automatically repeat training
failures, and releases the GPU through the normal cleanup path when the probe
finishes or fails. Authentication and other unexpected errors require inspection.

Logs, each attempt's allocation history and the frozen source ZIP are under
`benchmarks/results/colab-cli-a100-grpo-vllm-probe/`; the continuous log is
`allocation-retry.log`. On macOS, a temporary `caffeinate` assertion prevents
idle sleep while this controller runs. The laptop still needs to remain open,
powered, and connected. Waiting for capacity does not establish vLLM compatibility
or complete the full training run.

The user also requested an alert on assignment. `notify_a100_allocation.py`
watches the retry status and requests one local macOS desktop notification
only when an A100 model name is confirmed. Waiting/retry states do not announce
success; a stopped controller or failed probe gets a separate attention alert.
The watcher is running with the existing controller. Its log and notification
request receipt are `notification.log` and `notification.json` in the operator
directory. Receipt success means macOS accepted the notification request;
visible delivery depends on the laptop's notification settings. No email or
third-party messages are sent.
