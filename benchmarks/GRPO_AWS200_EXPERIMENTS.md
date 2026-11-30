# Four-L4, 200-query GRPO pilots

Status: AWS accepted single-L4 job `qwen-grpo200-compat-20261130175116-cda307`; its latest observed state is Pending, waiting for capacity. Four-GPU training has not started. The supervisor will verify both group sizes, source, frozen input and kernel hashes before submitting the four-L4 job. This design was recorded before observing new model outputs.

The user requested four parallel 200-query pilots with Qwen3.5-9B, then removed the project runtime cutoff. AWS account `617847241307`, region `us-east-2`. Training uses one SageMaker `ml.g6.12xlarge` instance containing four L4 GPUs. There is no inference endpoint or warm pool. SageMaker releases the managed instance after the container exits successfully or fails.

## Frozen population and arms

`grpo/aws200-v1/` records 200 distinct training queries: 100 TPC-H and 100 TPC-DS SQLStorm queries, selected from the existing eligible **training** pool. All arms use the same balanced order. Original SQL selection requires stable, nonempty development outputs with at most 10,000 rows and a median of three SF0.1 executions between 10 ms and 1 second. This wider timing band supports a larger diagnostic than the separate 40-query Colab pilot; it is selected before inspecting model outputs. The manifest records rejections and source hashes.

The 32 frozen validation queries are unchanged from the small pilot. Test query indices, exact SQL, and query-family signatures are checked only for disjointness; no test generation, reward, learning, or tuning occurs. The sample is diagnostic, not representative of all 4,400 training queries or the full test benchmark.

| Arm | Input | Reward | Candidates per query | Updates | Training exposures |
| --- | --- | --- | ---: | ---: | ---: |
| SQL current | SQL | Existing v3 | 3 | 50 | 200 |
| EXPLAIN current | SQL + original EXPLAIN ANALYZE | Existing v3 | 3 | 50 | 200 |
| EXPLAIN speed | SQL + original EXPLAIN ANALYZE | Speed only | 3 | 100 | 400, two passes over the same 200 |
| EXPLAIN speed, more candidates | SQL + original EXPLAIN ANALYZE | Speed only | 8 | 50 | 200 |

Four prompts per update gives 4,000 sampled training completions across the arms. The 50-update speed adapter is retained from checkpoint 50 of the 100-update run, allowing matched short/long comparisons. Base SQL and base EXPLAIN states are also evaluated. All seven states get one greedy response on the same 32 validation queries. A separate training-only headroom diagnostic samples eight candidates on each of the first 16 training queries, without feedback or repair.

The model remains `Qwen/Qwen3.5-9B`, revision `c202236235762e1c871ad0ccb60c8ee5ba337b9a`. Seed 0, NF4 double quantization/BF16 compute, LoRA rank16/alpha32, learning rate1e-5, GRPO beta0, thinking off, completion budget1024, context4096. Actual prompts, initial adapter hashes, receipts, optimizer steps, software, logs, and outputs are retained. Input SQL is not truncated.

Current reward retains copies and unchanged plans at0 and bad outputs at−2. Speed-only reward removes correctness bonuses and resource weights, using clipped log2 speedup with the existing 10% log-symmetric neutral band, while retaining correctness and copy/plan gates. No completion-length or verification-duration penalty is added. Training correctness keeps the user's unlimited verification setting; query execution guards are separate from an overall job runtime cutoff.

## Compatibility and efficient execution

All original profiles, development/timing/verification databases, frozen manifests, and source packaging are prepared locally before allocating GPUs. Source and payload checksums are verified again in the container. The AWS PyTorch CUDA13 image is pinned by digest `97bfa9abd3a499ec60c48df7559432ff1ed37b1dffac7608457026e44428cc13`.

The earlier Colab L4 fast-kernel check passed. Its CPython3.13/sm89 causal-conv1d wheel is recovered, hashed, and reused rather than recompiling while four GPUs sit idle. AWS must pass a fresh numerical check with the pinned torch2.14/CUDA13 environment. Flash-linear-attention remains enabled. The existing vLLM L4 probe failed because GPU utilization0.4 left no cache blocks; these pilots use the Transformers fallback rather than repeating that known failure four times. No vLLM throughput improvement is claimed.

A temporary `ml.g6.2xlarge` single-L4 training job must finish two GRPO updates for each of the three- and eight-candidate configurations on the first eight training queries using this exact source bundle. Only after its receipt passes will the four-L4 job be submitted. The small compatibility adapter is not used to initialize the actual arms. Each actual arm starts from the same base and seed.

The four actual arms have one independent trainer per GPU with disjoint CPU affinity. Correctness checks can run in parallel under a cross-process shared lock. Timing and resource profiling take an exclusive host lock, excluding all other SQL verification/execution while measurements run. GPU training/generation can continue on other GPUs; CPU affinity limits scheduling contention, but shared-host memory/I/O effects remain a limitation. No claim of perfectly dedicated physical-host conditions is made.

Each trainer saves checkpoints every10 updates; the longer arm retains checkpoint50. SageMaker synchronizes `/opt/ml/checkpoints` to S3. Lightweight logs, raw responses, prompts and DuckDB profiles are backed up periodically; final adapters are model artifacts. A failed arm stops the remaining local worker processes and fails the job. There are no automatic paid job retries.

## Runtime and cost

**No project-imposed wall-clock cutoff is configured.** Completion is defined by the optimizer-update counts, followed by validation response generation and artifact saving. AWS rejected an empty stopping condition as a zero runtime, before allocating compute. A subsequent request for the documented 28-day maximum was rejected because this account has a lower runtime quota. The launcher now discovers and supplies the actual account ceiling (432000 seconds at preflight), without requesting any quota increase. This is an unavoidable API/account ceiling, not the removed four-hour project cutoff. The managed service does not offer an infinite-runtime setting. [AWS stopping-condition documentation](https://docs.aws.amazon.com/sagemaker/latest/APIReference/API_StoppingCondition.html)

The live Ohio price-list query on November30,2026 returned:

- Single-L4 compatibility job: `ml.g6.2xlarge-training`, $1.222 per instance-hour.
- Four-L4 pilots: `ml.g6.12xlarge-training`, $5.752 per instance-hour.
- Eight-A100 comparison: `ml.p4d.24xlarge-Training`, $25.251286 per instance-hour; current training quota0.

Four hours on the four-L4 instance would cost $23.008 in training compute; this is an illustration, **not a spending cap or completion guarantee**. Storage, requests, data transfer, and compatibility-test usage are additional. Actual wall time, training time, and available AWS billable-time fields will be retained. [AWS pricing](https://aws.amazon.com/sagemaker/ai/pricing/)

## Correctness, performance and outputs

After GPU compute is released, the Mac checks all generated validation outputs using strict schema, multiplicity, values, NULLs and specified ordering on development and four verification databases. Exact SQL identity is labeled separately. Finite-fixture agreement is empirical evidence, not universal semantic proof. Invalid, non-equivalent and unverified outputs remain visible.

Paired timing uses a warm-up then five alternating original/rewrite executions, two DuckDB threads,4GB memory, DuckDB1.4.3. The standing benchmark rule kills a rewrite taking over4× the measured original runtime; this per-query execution guard is distinct from the removed overall job cutoff. A timing timeout preserves any already-completed equivalence finding. Training retains the existing reward's execution guard and unlimited correctness-check setting. Raw JSON profiles retain engine CPU time, memory, spills and bytes read/written; process CPU/I/O deltas are retained where available. Summaries distinguish copies, changed plans, regressions, gains, group reward variation and fallback-to-original policy ratios. Generation/verification costs are excluded from SQL-only speedup and reported separately.

The laptop can disconnect during managed AWS training; GPU release does not depend on a laptop controller. Local CPU evaluation/publication resumes when the Mac is available. Live progress is `grpo_aws200.status.json`. Final files are `grpo_aws200.csv`, `grpo_aws200.summary.json`, and `grpo_aws200_outputs.zip`. Detailed local artifacts are under ignored `benchmarks/results/grpo-aws200-v1/`; the launch receipt gives their private S3 prefix. Collaborators need the separately documented S3 permissions. Adapters/checkpoints are stored in S3 and excluded from Git.

## Running

```sh
uv run scripts/prepare_grpo_aws200.py
# Prepare profiles/databases and recover the existing verified L4 kernel first.
uv run scripts/launch_grpo_aws200.py launch --compatibility
# A supervisor verifies its completed two-update receipt before the full launch.
uv run scripts/launch_grpo_aws200.py launch
```

The source and inputs are committed on branch `grpo-aws-200`. Local tests check frozen split separation, fixed training budgets, no project runtime cap, cross-process timing exclusion, scoped role documents and unchanged normal notebook behavior. GPU operation is established only by actual AWS receipts. The AWS MCP connector returned an unavailable-tool error; authenticated boto3 is used instead, with bounded request timeouts and no credentials in source or artifacts.
