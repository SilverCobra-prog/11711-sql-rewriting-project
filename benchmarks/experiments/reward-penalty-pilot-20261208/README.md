# Same-plan penalty GRPO pilot

Three independent runs compare terminal rewards of **−0.5, −1, and −2** when a
verified equivalent rewrite has the same SQL AST or DuckDB physical plan as its
original. Invalid, inequivalent, incomplete, or timed-out trajectories remain
**−2** in all arms. Other reward terms, the training cohort, and optimizer hyperparameters are held fixed.
Hardware and rollout backends can differ because of capacity limits; these
are exploratory pilots rather than hardware-matched ablations.

Each arm starts from the pinned Ministral 3 14B BF16 base with fresh rank-16 LoRA,
seed 0, and runs **25 optimizer updates on the same 100 queries**. The cohort is
a deterministic stratified sample of v8 golden training: 95 SQLStorm and 5 DuckDB
queries. Validation, OOD test, and ID test overlaps are checked before training.
The source export contains original SQL only, without rewrite targets or review
reasoning. The final checkpoint-185 experiment is not resumed or overwritten.

GRPO uses four trajectories per query and four queries per update. Each trajectory
may inspect up to three iterative rewrites, receives original EXPLAIN ANALYZE
context, and gets one terminal reward. The learning rate is 1e-5, KL coefficient
0, and completion budget 8,192 tokens. SQL verification is capped at 60 seconds,
and each trajectory has a cumulative 300-second SQL-work budget. Original-query
profiling and fixture preparation finished before GPU allocation.

Execution uses AWS account `617847241307`, region `us-east-2`, and Colab.
The user explicitly prohibited Modal. Initial RTX capacity requests were stopped
when an L40S became available. The user subsequently authorized additional GPU
workers and migration to faster GPUs, preserving optimizer checkpoints.
SageMaker jobs have a 12-hour hard runtime limit. Allocation and installation
are not completed training updates. The requested seven-hour completion time
is a target, not a verified runtime guarantee.

Inputs, separate per-arm checkpoints, and final adapters use:

`s3://sql-rewriting-data-617847241307-use2-20261122/experiments/reward-penalty-pilot-20261208/`

The execution role is scoped to these experiment outputs, the four required
native databases, the pinned training-image repository, and this job's logs.
AWS IAM Access Analyzer returned no policy findings.

## Parallel execution and recovery

The initial one-L40S worker completed update 1 (four queries) in approximately
20 minutes, then failed with CUDA OOM during the next update's batched prefill.
Its complete optimizer checkpoint remains in the experiment S3 prefix. It is
not a completed pilot. The initial Colab attempt also failed before another
update because its preinstalled torchao was incompatible with Transformers.

The current parallel setup is recorded in the local results directory:

- `parallel_state.json`: selected AWS jobs and completed arms.
- `upgrade_workers.json`: queued faster GPU replacements and handoff receipts.
- `reward-penalty-a100-*.json`: Colab worker assignments and exit status.
- `parallel_results/`: validated completed adapters and per-arm logs.

The −0.5 arm has a 96-GB AWS RTX retry, resuming the saved update-1 checkpoint.
The first RTX attempt found an incompatible preinstalled FlashAttention extension;
the corrected bootstrap removes that extension. The cached 80-GB Colab A100 is
assigned to the −1 arm with vLLM. The current retry creates a clean environment using uv,
avoiding Colab's old system packages and missing ensurepip. Each setup has
bounded retries on the same GPU; a newer completed optimizer checkpoint must
not be silently replaced by an older one.

Independent AWS L40S workers also cover −1 and −2 until their replacements
complete a verified optimizer checkpoint. Transformers generation
runs one trajectory at a time with 512-token prefill chunks to bound memory.
The GRPO group remains four trajectories per query, and the optimizer batch
remains four queries / sixteen trajectories. BF16, rank-16 LoRA, the frozen
100-query cohort, reward definitions, seed, and context limits remain unchanged.

RTX workers and a four-L40S worker are queued as possible upgrades. Before a
handoff, the controller makes a separate S3 snapshot of the latest complete
checkpoint, checks the required weights/optimizer/scheduler/RNG/trainer/query
files and sizes, then waits for the replacement to acknowledge loading it.
The slower source worker is stopped after that acknowledgment. Queued upgrade
requests are distinct from disposable capacity-race alternatives.

Colab receives refreshed, short-lived GET URLs for frozen inputs and a POST
policy restricted to its own experiment-output prefix. The local controller
refreshes credentials through the AWS CLI process provider and streams updated
capabilities over the existing encrypted SSH channel. Large optimizer uploads
have a 300-second socket timeout; AWS account credentials are not copied to
Colab. Checkpoints and journals upload to S3 periodically and at termination.
The Colab queue can reuse available A100 capacity for an unfinished AWS arm by
resuming that arm's own checkpoint. A worker releases its GPU on completion.

The local supervisors run as persistent command sessions; the local machine and
its network connection must remain available. They collect complete 25-update,
100-query receipts and adapter weights before reporting an arm as complete.
Diagnostics from an interrupted, unsaved update are excluded from resumed
training summaries; original logs remain preserved for audit.

## Interpretation and validation

The report compares training no-effect, changed-equivalent, and failure rates.
These are single-seed training diagnostics, not held-out generalization results.
Raw rewards use different scales and cannot alone select the best penalty.
Hardware, GPU count, and rollout backend are recorded in each training receipt
and the final report. Changes in hardware/backend can affect sampled SQL and
measured latency, and therefore confound a strict reward ablation.

Local checks passed: 14 reward tests, four SQL-budget tests, two checkpoint
history recovery tests, and the rollout microbatch regression test. Full GPU
validation is established by actual completed optimizer updates, separately
from these local checks.

Files include `config.json`, `train.indices.json`, `train.jsonl`, source receipts,
per-job request JSON, and scoped execution policies. Frozen original SQL,
profiles, fixtures, failed-worker logs, and checkpoint snapshots remain on S3.
