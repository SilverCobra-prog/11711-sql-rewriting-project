# Small GRPO experiments

Status: inputs frozen and local checks passed; training has not yet started. An initial A100 allocation lost its kernel connection before the launcher ran; L4 returned 503 and H100 was rejected for entitlement/quota. All were released. The controller now uses a scoped proxy authentication compatibility fix before retrying. This document specifies the experiment before observing GPU results. Live progress is written to `benchmarks/grpo_small_v1.status.json`.

## Purpose and data

The partner's v2 smoke run did not show an aggregate improvement under repeated, paired DuckDB timing. This pilot tests whether useful candidates exist, whether original execution profiles help, and whether reward design, candidate count, or more updates improve learning. It does not train on or evaluate the held-out test set.

`grpo/small-v1/` contains 40 frozen training queries and 32 frozen validation queries from SQLStorm over TPC-H and TPC-DS. Each set is balanced between the two databases; every four-query training prefix is balanced. Selection uses only original SQL executions: one SELECT, at most 700 SQL tokens, stable nonempty development results, and at most 10,000 result rows. Training originals have a median runtime of 50 ms–1 second on the SF 0.1 timing database. This deliberately favors measurable queries and is not representative of the full workload.

Preparation verifies that training, validation, and test query indices, exact SQL hashes, and defined leakage-family signatures are disjoint. Test SQL is read only for these disjointness checks. No test responses or timings influence selection, rewards, or tuning. The manifest records hashes, selection rules, and source split provenance. `prepare_grpo_small.py` reproduces selection; `load_frozen` rejects modified input files.

## Matched arms

| Evaluation | Input | Reward | Candidates per prompt | Updates |
| --- | --- | --- | ---: | ---: |
| Base SQL | SQL | No training | — | 0 |
| Base EXPLAIN | SQL + original EXPLAIN ANALYZE | No training | — | 0 |
| SQL current | SQL | Current v3 | 3 | 5 |
| EXPLAIN current | SQL + original EXPLAIN ANALYZE | Current v3 | 3 | 5 |
| EXPLAIN speed, short | SQL + original EXPLAIN ANALYZE | Speed only | 3 | 5 |
| EXPLAIN speed, longer | SQL + original EXPLAIN ANALYZE | Speed only | 3 | 10 |
| EXPLAIN speed, more candidates | SQL + original EXPLAIN ANALYZE | Speed only | 8 | 5 |

The five-update speed adapter is checkpoint 5 of the ten-update arm. Four training runs require 25 optimizer updates and 400 sampled completions. Each update consumes four prompts; longer training extends the same frozen prefix from 20 to 40 queries. All arms start from the pinned `Qwen/Qwen3.5-9B` base revision `c202236235762e1c871ad0ccb60c8ee5ba337b9a`, with seed 0 and identical initial adapter hashes.

Common configuration: NF4 double quantization with BF16 compute, LoRA rank 16/alpha 32, learning rate 1e-5, GRPO loss, beta 0, temperature 1, thinking disabled, 1,024 completion tokens and a 4,096-token context. Three-candidate training uses response microbatch 3 with accumulation 4; eight-candidate training uses microbatch 4 with accumulation 8. No completion-length penalty, SFT, demonstrations, or adaptive group gating is introduced.

Current reward is the repository's v3 reward, not the partner's older v2 reward. Invalid, truncated, non-equivalent, and failed outputs receive -2; copies and equivalent unchanged plans receive 0. Speed-only reward keeps these gates, removes correctness bonuses and resource weights, and uses `clip(log2(original_time / rewrite_time), -1, 1)` outside the existing log-symmetric 10% neutral band. Original EXPLAIN ANALYZE outputs are collected once and frozen across arms. Prompts retain the original SQL, fit the token budget explicitly, and record the exact messages and hashes.

A separate headroom diagnostic samples eight independent base-model candidates for each of the first 16 **training** queries (128 responses), without repair or feedback. This measures whether the current prompt can discover correct, faster changed plans at all. It is not deployed best-of-eight validation performance.

## Execution and safeguards

Run from the experiment branch:

```sh
uvx --from google-colab-cli python -u scripts/run_grpo_small.py
```

The controller requests A100, L4, then H100, rotating only after unallocated capacity failures. One GPU is active at a time, and all matched arms run on that allocation. No credits are purchased. The hard budget is four allocated GPU hours or 40 existing compute units; usage is polled every minute with a one-minute consumption allowance. The laptop controller must remain awake and connected; `caffeinate` prevents idle sleep. Results and adapters are downloaded between stages. Allocation failure is not training progress.

A two-update vLLM compatibility probe runs first. It must pass the existing LoRA synchronization checks; otherwise every actual training arm uses the Transformers fallback. The backend and probe logs are retained. vLLM success or speedup is not assumed. GPU memory or other paid-stage failures stop the controller for inspection rather than repeatedly consuming credits.

The runtime is released before CPU validation on the Mac. The frozen validation set gets one greedy response per query per state (224 responses total), with length-sorted batches of two and no retries or repair. Raw outputs, parsed rewrites, token counts, prompts, adapter identities, initial adapter hashes, software versions, GPU identity, logs, and training reward outcomes are retained. Raw DuckDB training profiles and execution durations are also saved. Installation time counts against the GPU budget.

Startup diagnostics: `google-colab-cli` 0.8 passes `extra_params` for the runtime proxy, while the installed `jupyter-kernel-client` 0.9 WebSocket builder ignores those parameters and forwards neither the manager's HTTP headers nor the proxy query parameter. Google's current fork main branch also retains that builder, so pinning that branch alone does not solve this. `colab_proxy_cli.py` adds the same existing runtime token to kernel-channel WebSocket proxy headers and query parameters, without printing credentials or changing model execution. The fix is scoped to this controller invocation. See [Google CLI configuration](https://github.com/googlecolab/google-colab-cli/blob/main/pyproject.toml) and [kernel transport source](https://github.com/googlecolab/jupyter-kernel-client/blob/f18e982c3265df5e923aa9def101ab3fd737e139/jupyter_kernel_client/wsclient.py). Transport success still requires a real runtime check. Failed-start usage counts toward the same 40-unit budget across controller restarts; unavailable GPU entitlements are skipped after rejection.

## Correctness and timing

`evaluate_grpo_small.py` checks each candidate against the original on the development database and four verification variants, using the repository's strict schema/row/multiplicity/order comparison. Exact byte SQL copies can pass through SQL identity. Execution equality on finite fixtures is empirical evidence, not a proof of semantic equivalence. Invalid and unverified outputs remain visible in the results.

Timing uses the same SF 0.1 database and DuckDB 1.4.3 configuration, two threads and a 4 GB memory limit. Each equivalent candidate has a warm-up followed by five alternating original/rewrite executions; the reported ratio uses their medians. Performance measurements are isolated. Full original/rewrite DuckDB JSON profiles, peak buffer memory, spill size, engine CPU time, bytes read/written, and process CPU/I/O deltas are saved. Engine memory and process-wide CPU/I/O have different scopes; cached reads may report zero physical I/O.

The summary includes output validity, equivalence, AST copies, changed plans, gains over 1.1×, regressions below 1/1.1×, reward group variation, and positive candidate frequency. Aggregate fallback ratios assign 1× to copies, unchanged plans, invalid outputs, and unverified outputs, using common original latency weights. This is a calculated policy that retains the original when a candidate fails; it excludes generation and verification overhead. Raw paired ratios are retained separately.

Results will be exported to `benchmarks/grpo_small_v1.csv` and `benchmarks/grpo_small_v1.summary.json`. Detailed artifacts live under ignored `benchmarks/results/grpo-small-v1/`, with final adapters in per-arm ZIP files. This is a one-seed diagnostic with a tiny, selected validation sample: conclusions must distinguish candidate availability, learning signal, and measured validation performance. It does not establish statistical significance or held-out test gains.

## Local validation

The GRPO unit suite checks frozen split separation, balanced prefixes, speed reward behavior, matched response budgets, prompt construction, unchanged audit return values, adapter synchronization helpers, and normal notebook reproducibility. The source bundle is compiled before requesting a GPU. Actual GPU compatibility and experiment results require the remote run and will be documented after completion.
