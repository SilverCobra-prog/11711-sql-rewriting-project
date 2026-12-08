# GRPO same-plan penalty sweep (100 training queries)

Three iterative-GRPO runs that differ only in the reward for a final submission whose SQL
AST or DuckDB physical plan matches the original's: **-0.5**, **-1** or **-2**. Each run
trains on the same 100 golden training queries, and each adapter is then scored on
validation and both test sets.

## What is trained

- **Script:** `scripts/train_iterative_grpo.py`, the multi-turn tool loop of
  [ITERATIVE_GRPO.md](ITERATIVE_GRPO.md):
  - up to three candidates;
  - `profile_query` and `check_results` feedback;
  - only the submitted SQL is rewarded.
- **Replay fix included:** each turn's tool calls are now parsed and executed once. See
  [The tool-call replay fix](#the-tool-call-replay-fix).
- **Starting point:** the pinned Ministral 3 14B base model with a fresh LoRA, as in the
  checkpoint 185 run.
- **Settings:**
  - rank 16, learning rate 1e-5;
  - 4 prompts x 4 rollouts per update, 25 updates;
  - 8,192-token completion budget, 7 tool rounds;
  - 60 s verification timeout and 300 s SQL budget per trajectory.
- **Reward:**
  - same AST or same plan: -penalty. Both share one penalty, so identical SQL never scores
    above a rewrite that only reaches the same plan.
  - invalid, inequivalent, uninspected or timeout: -2.
  - otherwise: 0.10 + 0.75 speed + 0.15 resources.
- **Where the penalty is set:** `--same-plan-penalty`, stored as
  `CFG.iterative_same_plan_penalty`. Spawned SQL workers inherit it, and every episode reset
  reapplies it.

| Experiment | Same AST / same plan reward |
| --- | ---: |
| `rl100_pen05` | -0.5 |
| `rl100_pen1` | -1 (the checkpoint 185 setting) |
| `rl100_pen2` | -2 (same as an inequivalent rewrite) |

## Training queries

[`benchmarks/rl/v8_golden100_seed11711.jsonl`](benchmarks/rl/v8_golden100_seed11711.jsonl),
built by `python scripts/sample_rl_golden100.py`.

- **Source:** 100 of the 740 split-v8 golden training queries, the ones with a verified
  rewrite above 1.1x in two timing rounds.
- **Sampling:** stratified by database with seed 11711:
  - 39 StackOverflow DBA;
  - 29 TPC-DS SF0.01;
  - 21 TPC-H SF0.01;
  - 7 JOB;
  - 4 DuckDB in-memory fixtures.
- **Order:** rows are shuffled, and that is the training order.
- **Excluded from the pool:**
  - the 35 ID-test queries, which are not golden in v8;
  - all validation and test queries;
  - 4 DuckDB fixtures that read external files.
- **Prompt contents:** only the original SQL and its measured `EXPLAIN ANALYZE`. Reference
  rewrites never reach a prompt or a reward.
- **Checked:** all 100 prepare cleanly with `grpo_golden.py --prepare`.

## Evaluation

After training, each adapter is merged and generates one greedy single-turn rewrite per
query, using the SFT prompt (as for `rl185`, base and SFT). It covers:

- validation (100);
- OOD test (271, Effi-SQL excluded);
- ID test (35).

`scripts/evaluate_ministral_sft.py` then scores everything locally:

- exact result equivalence on the benchmark fixture;
- paired timing, 5 alternating runs, with a confirmation round above 1.1x.

The evaluator now stores each rewrite's original and rewrite medians. Each eval set reports:

- equivalence rate;
- equivalent rewrites;
- faster and slower counts;
- rewrites above 1.1x (first round, and both rounds);
- median and geometric mean speedup over equivalent rewrites;
- total time reduction, `100 * (O - R) / R` over equivalent rewrites.

## Running it

Each variant needs one GPU with room for the BF16 model plus colocated vLLM. The Colab
**G4** (RTX PRO 6000, 96 GB) is the GPU the 8-GPU run used per process. H100 also works.

1. **Sign in to AWS.** The training databases are fetched with presigned S3 URLs:
   ```sh
   aws login --profile sqlrw3
   ```
2. **Smoke test** (2 updates on 8 queries, 4 queries per eval set, about 1-2 h per session):
   ```sh
   python scripts/run_rl_penalty_sweep.py --smoke
   ```
3. **Full sweep.** This runs three Colab sessions in parallel, then the local evaluation and
   the table:
   ```sh
   python scripts/run_rl_penalty_sweep.py
   python scripts/run_rl_penalty_sweep.py --concurrency 1   # if only one GPU session is allowed
   ```

**Results:**

- Each variant goes to `benchmarks/results/ministral-rl100-penXX-g4/`:
  - `runtime.log` and `status.json`;
  - `<experiment>/rl/`: `training_log.jsonl`, `final_rewards_rank0.jsonl`, and the
    `grpo_training.json` receipt;
  - `<experiment>/adapter/`;
  - `responses.jsonl` and `evaluation.jsonl`.
- The comparison goes to `benchmarks/results/rl100-penalty-sweep.json`.

**Time limits:** training stops at an optimizer step after 20 h (`RL_TRAIN_HOURS`), inside
Colab's 24 h session limit. If that happens, `grpo_progress.json` is written in place of
`grpo_training.json`, and the adapter is still saved and evaluated. Time per update on one
GPU (16 rollouts) has not been measured yet; the smoke run's `training_log.jsonl` gives it.

## The tool-call replay fix

**What the parser does:** TRL 1.18.2 parses a post-tool turn with
`tokenizer.parse_response(new_ids, prefix=rollout_so_far)`. The parser keeps only the text
after the **last** `start_anchor` in the decoded prefix.

**What went wrong:**

- The training tokenizer used `'[/INST]'` as its only anchor.
- Ministral's template never writes another `[/INST]`, because tool results go in
  `[TOOL_RESULTS]...[/TOOL_RESULTS]`.
- So every later turn re-parsed every earlier tool call, and TRL executed them again.
- Those re-runs used up the 6-call inspection budget and the SQL budget, and calls made after
  `submit` failed.
- This probably explains most of the ~75% tool-failure rate in the checkpoint 185 run.

**The fix:** the anchor is now `['[/INST]', '[/TOOL_RESULTS]']`, so each turn parses only its
own output.

**Checking it:** `scripts/check_tool_call_parsing.py` replays a three-turn episode with the
real tokenizer. It passes with the fix and fails on the old anchor:

```sh
uv run --no-project --with transformers==5.22.2 --with jinja2 python scripts/check_tool_call_parsing.py
```
