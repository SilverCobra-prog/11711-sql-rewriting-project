# Final RL model at checkpoint 185

Checkpoint 185 was the last saved update before the training worker ran out
of GPU memory during update 188. Updates 186 and 187 were lost. The run is
frozen at 740 queries. **Do not resume training on the remaining 35 queries.**

See the [validation results](../benchmarks/experiments/reward-penalty-pilot-20261208/CHECKPOINT_VALIDATION_RESULTS.md)
for all four checkpoints and the [archive guide](S3_CHECKPOINT_ARCHIVE.md)
for download instructions.

## Model and weights

- Base model: `mistralai/Ministral-3-14B-Instruct-2512-BF16`.
- Base revision: `e4cc03482199411cf0051723b3303e2c6a93c8b6`.
- Starting policy: pinned BF16 base with a fresh rank-16 LoRA adapter; no SFT adapter.
- Final optimizer step: **185**.
- Distinct training queries represented in the checkpoint: **740**.
- Modal artifact volume: `sql-rewriting-iterative-grpo-artifacts`.
- Canonical adapter/checkpoint directory:
  `ministral-base-iterative-grpo-golden-v3/checkpoints/checkpoint-185/`.
- Final selection marker on that volume:
  `ministral-base-iterative-grpo-golden-v3/final_checkpoint.json`.
- Local final checkpoint download directory:
  `benchmarks/results/ministral-base-iterative-grpo-golden-v3-downloaded/queries-000740/checkpoint/`.

Use **the adapter from checkpoint 185** with the pinned base model for subsequent
inference or evaluation. The adapter is not a standalone copy of the full base
model. The checkpoint also includes optimizer, scheduler, trainer and eight RNG
states. The download agent writes `download_complete.json` with file sizes and
SHA-256 hashes after the local copy finishes; `trained_queries.json` records the
exact cumulative query IDs and interval IDs. Earlier 200/400/600-query checkpoints
and their download receipts remain available.

## Dataset split v8

The original v7 manifests remain frozen for checkpoint reproducibility. The new
[v8 split](../benchmarks/splits/v8/README.md) moves the **35 remaining golden queries**
out of training and into a separate **in-distribution test set**.

| Partition | DuckDB Benchmarks | SQLStorm | Total |
| --- | ---: | ---: | ---: |
| Golden training used by checkpoint 185 | 34 | 706 | **740** |
| Silver training pool, unused by this RL run | 345 | 3903 | **4248** |
| Full training pool | 379 | 4609 | **4988** |
| Validation | 7 | 93 | **100** |
| New ID test | 35 | 0 | **35** |

The **271-query OOD test set** (JOB, TPC-DS, DSB and TPC-H) is unchanged. Effi-SQL
remains excluded. Report the 35-query ID and 271-query OOD results separately.

Relevant files:

- [Golden training](../benchmarks/splits/v8/golden.jsonl) and [query IDs](../benchmarks/splits/v8/golden.indices.json).
- [New ID test](../benchmarks/splits/v8/id_test.jsonl) and [query IDs](../benchmarks/splits/v8/id_test.indices.json).
- [ID reference rewrites](../benchmarks/splits/v8/id_test.references.jsonl), for evaluation only.
- [OOD test](../benchmarks/splits/v8/ood_test.jsonl).
- [Checkpoint cutoff and exact trained IDs](../benchmarks/splits/v8/rl_training_cutoff.json).
- [Counts and file checksums](../benchmarks/splits/v8/summary.json).

The ID set is a **post-hoc ordered tail**, selected after training started because
of the compute budget. Its queries have no gradient updates in checkpoint 185;
some were processed in the later discarded work. Related SQL templates and
schemas may appear in training. This is not a prespecified, randomized,
family-isolated test set. Never include ID reference rewrites or historical
manual-review logs in a model prompt or training input.

## Verification and status

Verified the selected checkpoint contains its adapter, optimizer, scheduler,
trainer state and all eight RNG files. Its recorded golden-file checksum and
cumulative 740 query IDs match the frozen v7 training order. Verified v8 partition
counts, training/ID disjointness, original-query hashes, and all manifest hashes.
Validation, silver and OOD files remain byte-identical to v7.

Training GPUs have been released. No OOM recovery training was launched. The
previously staged five-minute SQL budget does not change these frozen weights.
