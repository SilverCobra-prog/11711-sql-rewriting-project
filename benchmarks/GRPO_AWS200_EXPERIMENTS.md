# Four-L4, 200-query GRPO pilots

Status: full training is held by the user. The queued four-L4 AWS job `qwen-grpo200-20261201003513-828281` was stopped before training began. Both earlier single-L4 compatibility shapes passed. Do not submit another full run until the user explicitly requests it.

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

The model remains `Qwen/Qwen3.5-9B`, revision `c202236235762e1c871ad0ccb60c8ee5ba337b9a`. Seed 0, NF4 double quantization/BF16 compute, LoRA rank16/alpha32, learning rate1e-5, GRPO beta0, thinking off. Before any AWS model outputs, the user raised concern about output truncation: the common completion budget is now2048 and context5120, preserving the previous3072-token input allowance. This applies to every training arm, validation state, headroom sample and compatibility test. Actual prompts, initial adapter hashes, receipts, optimizer steps, software, logs, and outputs are retained. Input SQL is not truncated.

Every AWS training arm uses one response per training microbatch. Gradient accumulation is 12 for three candidates per query and 32 for eight candidates, preserving four prompts per optimizer update. The selected vLLM engine schedules at most two live sequences; this generation setting is separate from the training microbatch. Both training shapes completed two real optimizer updates and passed the frozen-base and actual sampler-adapter audits before the four-GPU submission.

The200 original queries have median393.5,95th-percentile612 and maximum694 SQL tokens. The saved Colab base-SQL validation responses had0/32 cap hits and a maximum543 output tokens, which does not rule out longer rewrites. This is a budget for the selected pilot; it is not sufficient by definition for every query in the full benchmark. Larger limits can increase cache requirements, while actual decoding work increases only when responses use the extra tokens. Cutoffs remain explicitly labeled as invalid/incomplete.

Current reward retains copies and unchanged plans at0 and bad outputs at−2. Speed-only reward removes correctness bonuses and resource weights, using clipped log2 speedup with the existing 10% log-symmetric neutral band, while retaining correctness and copy/plan gates. No completion-length or verification-duration penalty is added. Training correctness keeps the user's unlimited verification setting; query execution guards are separate from an overall job runtime cutoff.

## Compatibility and efficient execution

All original profiles, development/timing/verification databases, frozen manifests, and source packaging are prepared locally before allocating GPUs. Source and payload checksums are verified again in the container. The AWS PyTorch CUDA13 image is pinned by digest `97bfa9abd3a499ec60c48df7559432ff1ed37b1dffac7608457026e44428cc13`.

The earlier Colab L4 fast-kernel check passed. Its CPython3.13/sm89 causal-conv1d wheel is recovered, hashed, and reused rather than recompiling while four GPUs sit idle. AWS must pass a fresh numerical check with the pinned torch2.14/CUDA13 environment. Flash-linear-attention remains enabled. The original vLLM L4 probe failed because GPU utilization0.4 left no cache blocks. A one-L4 sweep tests smaller internal batches, eager execution, and text-only loading. These are memory-feasibility changes; candidate counts and the2048/5120 budgets remain unchanged. No working configuration or speedup is claimed until receipts exist.

| Configuration | vLLM memory fraction | Internal live sequences | Prefill batch tokens | CUDA graphs |
| --- | ---: | ---: | ---: | --- |
| text-eager-2seq-45pct |0.45|2|1024|Disabled|
| text-eager-4seq-50pct |0.50|4|1024|Disabled|
| text-eager-4seq-55pct |0.55|4|2048|Disabled|
| text-graphs-2seq-55pct |0.55|2|1024|Enabled|

All configurations disable image/video inputs and multimodal processor caching, enable chunked prefill, and retain the fixed model and NF4/LoRA settings. Engine sequence limits affect scheduling, not the number of sampled candidates. The installed TRL emits a warning that vLLM0.34 exceeds its recommended0.33.x range; that warning is retained and is not assumed to explain the observed memory failure. A candidate must pass two real optimizer updates for both3- and8-candidate groups, preserve the actor's frozen base, demonstrate changed actor and loaded sampler adapters across updates, and use the current adapter for generation. Each configuration/group runs in a separate process to release GPU memory after failures.

Successful configurations receive a same-policy, fixed-length Transformers/vLLM generation comparison. The sweep stops after a working configuration has generation speedup at least1× for both groups, or selects the best observed passing configuration after the finite grid. If every passing vLLM configuration is slower in these measurements, the same one-L4 job also validates Transformers training for both group sizes before choosing that backend for the full pilots. These noisy microbenchmarks exclude synchronization, reward checks and optimization; they do not establish end-to-end training acceleration. GPU memory/utilization telemetry is retained alongside every probe. All failed configurations and logs remain in S3/local artifacts. The four-GPU launch remains gated by the successful configuration's source/input/kernel hashes.

References: [vLLM memory controls](https://docs.vllm.ai/en/latest/configuration/conserving_memory/), [pinned engine arguments](https://github.com/vllm-project/vllm/blob/v0.34.0/vllm/engine/arg_utils.py).

A temporary `ml.g6.4xlarge` single-L4 training job tests the configuration grid and must finish two GRPO updates for each of the three- and eight-candidate groups on the first eight training queries using this exact source bundle. Its larger CPU memory also leaves room for the sleeping inference engine. Only after its receipt passes will the four-L4 job be submitted. The small compatibility adapter is not used to initialize the actual arms. Each actual arm starts from the same base and seed.

The four actual arms have one independent trainer per GPU with disjoint CPU affinity. Correctness checks can run in parallel under a cross-process shared lock. Timing and resource profiling take an exclusive host lock, excluding all other SQL verification/execution while measurements run. GPU training/generation can continue on other GPUs; CPU affinity limits scheduling contention, but shared-host memory/I/O effects remain a limitation. No claim of perfectly dedicated physical-host conditions is made.

Each trainer saves checkpoints every10 updates; the longer arm retains checkpoint50. SageMaker synchronizes `/opt/ml/checkpoints` to S3. Lightweight logs, raw responses, prompts and DuckDB profiles are backed up periodically; final adapters are model artifacts. A failed arm stops the remaining local worker processes and fails the job. There are no automatic paid job retries.

## Runtime and cost

**No project-imposed wall-clock cutoff is configured.** Completion is defined by the optimizer-update counts, followed by validation response generation and artifact saving. AWS rejected an empty stopping condition as a zero runtime, before allocating compute. A subsequent request for the documented 28-day maximum was rejected because this account has a lower runtime quota. The launcher now discovers and supplies the actual account ceiling (432000 seconds at preflight), without requesting any quota increase. This is an unavoidable API/account ceiling, not the removed four-hour project cutoff. The managed service does not offer an infinite-runtime setting. [AWS stopping-condition documentation](https://docs.aws.amazon.com/sagemaker/latest/APIReference/API_StoppingCondition.html)

The live Ohio price-list query on November30,2026 returned:

- Original single-L4 compatibility type: `ml.g6.2xlarge-training`, $1.222 per instance-hour; its job was stopped before training.
- Replacement single-L4 sweep: `ml.g6.4xlarge-training`, $1.654 per instance-hour.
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
uv run scripts/monitor_grpo_aws200.py --sweep
# A supervisor verifies its completed two-update receipt before the full launch.
uv run scripts/launch_grpo_aws200.py launch
```

The source and inputs are committed on branch `grpo-aws-200`. Local tests check frozen split separation, fixed training budgets, no project runtime cap, cross-process timing exclusion, scoped role documents and unchanged normal notebook behavior. GPU operation is established only by actual AWS receipts. The AWS MCP connector returned an unavailable-tool error; authenticated boto3 is used instead, with bounded request timeouts and no credentials in source or artifacts.

## Single-response training retry (November 30, 2026)

The first vLLM sweep (`qwen-grpo200-sweep-20261130181925-ddfccd`) initialized the engine and generated responses, but every configuration failed during the first training update with CUDA allocation errors. No optimizer update completed; no four-GPU job was launched. AWS reported 1,318 billable seconds, approximately $0.606 at $1.654/hour, excluding storage and other charges. The instance was released. Raw failures are retained under `failed-sweep/` and the original private S3 artifact prefix.

The retry sets `train_microbatch_size=1` for every AWS pilot and compatibility probe. Three-candidate arms accumulate 12 single-response passes per optimizer update; eight-candidate arms accumulate 32. This preserves four prompts per update, candidate counts, optimizer-update counts, rewards, and the 2,048-output/5,120-context budgets. Only the number of responses differentiated at once changes. vLLM's generation scheduler remains separate. The ordinary Colab configuration keeps its previous defaults.

The same one-L4 sweep must finish two real optimizer updates for both candidate counts and pass the existing LoRA synchronization audits before the full four-L4 run can launch. Lower memory use and successful training remain unconfirmed until that GPU test passes.

The retry job `qwen-grpo200-sweep-20261130225525-9da8c6` completed its first optimizer update at 23:15:48 UTC on November 30. Its three-candidate probe reported step 1/2 after 389.865 seconds, peak PyTorch CUDA allocation 18,072,253,952 bytes (16.83 GiB), nonzero gradient norm 0.09277, and 12 generated responses. The first rollout took 223.518 seconds and generated 4,781 completion tokens; no response hit the 2,048-token cap. This proves the first accumulated training update fits; it does not yet prove the two-update synchronization audit, eight-candidate compatibility, or full pilots.


The single-response retry subsequently completed both three-candidate training updates in 709.631 seconds, with peak PyTorch allocation 18,453,508,608 bytes (17.19 GiB). It then failed in the separate `benchmark_rollouts` Transformers prefill, which still attempted all 12 sequences together. The sweep was stopped during initialization of its next configuration to avoid repeating a shared comparison failure. This was a measurement-stage failure after successful training.

The replacement comparison processes the same 12 greedy sequences and 128 new tokens per sequence one at a time for Transformers, while vLLM uses its configured bounded scheduler. Both backends still generate 1,536 tokens from the same trained policy. The receipt explicitly reports Transformers microbatch size 1 and vLLM engine settings. This measures these feasible scheduling configurations; it is not a comparison against an optimally tuned Transformers batch size and does not establish end-to-end training speedup. Training receipts and the LoRA audit are now saved before the optional speed comparison, and a comparison failure ends the sweep rather than repeating it for other engines. Training budgets and rewards are unchanged.


The corrected job `qwen-grpo200-sweep-20261130232523-d66626` passed the three-candidate probe: two optimizer updates in 700.792 seconds, with both policy and actual sampler-adapter hashes changing while frozen base hashes stayed unchanged. The bounded comparison completed: 1,536 new tokens per backend, Transformers microbatch 1 in 155.373 seconds, vLLM scheduling at most two sequences in 67.422 seconds, measured generation ratio 2.3045×. This is a fixed-length generation measurement on one trained policy, excluding synchronization, DuckDB rewards, optimizer work, and setup; it is not SQL execution speedup or end-to-end training speedup. Eight-candidate compatibility and the full four-L4 pilots were still pending at this observation.


Earlier AWS200 attempt costs are recorded separately in `grpo_aws200.attempts.json` from SageMaker billable-time fields: 1,318 seconds for the initial failed sweep and 1,221 seconds for the stopped comparison attempt, approximately $1.1665 combined. The first compatibility job never reached training. The running replacement and full pilots are excluded from that historical subtotal. Final publication adds the historical subtotal to the selected compatibility/pilot compute estimate, while retaining the separate amounts; storage, requests, transfer, and other billed phases remain excluded. The final archive also includes the successful compatibility launch, kernel check, training receipts, synchronization audits, and generation comparison receipts.


The successful single-L4 sweep completed at 00:33:58 UTC on December 1, 2026, with 3,234 billable seconds (approximately $1.4858 in compute). Including the earlier attempts, known compatibility-attempt compute is approximately $2.6524, excluding storage and other billed phases. The selected engine is eager, text-only vLLM with at most two sequences, 1,024 prefill tokens per scheduling batch, and GPU memory utilization 0.45. Both training shapes use microbatch 1, with accumulation 12 or 32. The eight-candidate case finished two updates in 1,593.419 seconds with peak PyTorch allocation 18,546,760,704 bytes (17.27 GiB). Its fixed-length comparison measured Transformers 142.595 seconds versus vLLM 65.730 seconds, a generation-only ratio of 2.1694×. Full receipts are summarized in `grpo_vllm_sweep.summary.json`; the final result archive retains the individual compatibility proof.


During the four-L4 capacity wait, read-only regional checks found an existing quota of one `ml.g6.12xlarge` training instance in both Virginia (`us-east-1`) and Oregon (`us-west-2`). The AWS Price List API returned the same $5.752/hour training price in both regions. However, `ecr:BatchGetImage` for the pinned AWS training image was explicitly denied by an organization SCP in both alternate regions for the current caller; the identical image check succeeded in Ohio. These results establish an image-verification restriction, not a directly tested SageMaker training denial. No alternate-region staging bucket or training job was created, no organization policy was modified, and the existing Ohio request remained queued.


## User hold and Modal smoke setup

The user subsequently requested Modal setup and smoke tests, explicitly reserving full training for a later instruction. The AWS full job was stopped while still Pending; its TrainingStartTime remained null, and its final AWS state is Stopped. The supervisor exited after observing the stop. Live local status is `held_by_user`. `USER_HOLD_FULL_TRAINING` in the ignored experiment directory prevents the launcher from making any AWS call for a full submission while the marker exists. Remove that marker only after a new explicit full-training request; compatibility probes remain separate. The spending guard was verified by a test that asserts the AWS session constructor is never called under the hold.

Modal setup and smoke observations are documented in `MODAL_SMOKE_TEST.md` and `modal_smoke.summary.json`. No full Modal training run has been authorized or launched.
