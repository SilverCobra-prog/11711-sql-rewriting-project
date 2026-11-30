# duckrl: GRPO + LoRA for DuckDB-aware SQL rewriting

Train Qwen3-8B and Mistral NeMo 12B to rewrite SQL for DuckDB, using DuckDB's
profiler as input and DuckDB execution as the reward.

```
duckrl/db.py              builds dev / verify_* / timing databases
duckrl/env.py             profile summarizer, tools, RewriteEnv, reward
scripts/prepare_tasks.py  filters raw queries into tasks.jsonl
scripts/train_grpo.py     TRL GRPOTrainer + LoRA (single-turn or agent mode)
scripts/smoke_test.py     CPU-only check of env + reward
```

## Quick start
```bash
pip install duckdb "trl>=1.18" peft vllm datasets trackio
python scripts/smoke_test.py .                      # no GPU needed
python scripts/prepare_tasks.py raw.jsonl tasks.jsonl --db-dir dbs --min-ms 50
python scripts/train_grpo.py --model Qwen/Qwen3-8B --mode agent --tasks tasks.jsonl --db-dir dbs
python scripts/train_grpo.py --model mistralai/Mistral-Nemo-Instruct-2407 --mode single --tasks tasks.jsonl --db-dir dbs
```

## Databases and what each is for
| DB | Seen by | Purpose |
|---|---|---|
| dev | model (tools, prompt profile) | profiling, quick result checks |
| verify_a / nulls / dups / sparse | reward only | equivalence on unseen data with edge cases |
| timing | reward only | larger data; median-of-5 latency with warm-up |

## Reward
```
no submission / not one SELECT / doesn't bind    -2
wrong result on dev or any verify DB             -2
rewrite times out (3x original + 0.5s)           -2
same AST as original (cosmetic edit)              0
same physical plan as original (timing DB)        0
otherwise   0.10                                  correct and the plan changed
          + 0.75 * speed(S)                       S = original latency / rewrite latency
          + 0.15 * mean(c(rows scanned), c(CPU time), c(peak memory))

speed(S) = tanh(sign(ln S) * max(0, |ln S| - ln 1.1) / ln 2)    0 within ±10%
c(x)     = clip(log2(x_original / x_rewrite), -1, 1)            ±1 at a 2x change
```
Rewards stay in [-2, 1]. The worst equivalent rewrite scores -0.80, so it always beats a
failure; 2× faster scores about +0.62 and 2× slower about -0.42 (before resource terms).
Submitting the original unchanged scores 0, so it is always a safe fallback, and rewrites
DuckDB plans identically are never timed, which keeps timer noise out of the reward.
Latencies are medians of 5 runs per query, original and rewrite alternating after one
warm-up each. Resource terms come from one DuckDB JSON profile per query on the timing
DB (`cumulative_rows_scanned`, `cpu_time`, `system_peak_buffer_memory`). Weights,
the neutral band and timeouts are fields of `env.Config`.

Completion length, time spent generating a completion, and time spent verifying
equivalence do not reduce the GRPO reward. Verification runs without a deadline
by default (`verify_timeout_s=None`), including the agent's `check_results` tool;
it can be explicitly capped through `env.Config` when needed. SQL execution
speedup and resource terms still measure the rewritten query itself. Query
timing/profiling deadlines and the trainer's generation token budget remain
separate controls.

## Real schemas and per-task databases
`db.build_tpc(out_dir, "tpch" | "tpcds")` builds the same dev / verify_* / timing roles on
real TPC-H or TPC-DS data with DuckDB's generators (SF 0.01 dev, SF 0.02 and perturbed
SF 0.01 verify, SF 0.1 timing). `env.register_task_dbs(task_id, dev, timing, verify)`
scores a task against its own schema's databases; unregistered tasks use `env.CFG`.
The Qwen3.5-9B GRPO benchmark uses both (see `benchmarks/QWEN35_COLAB_GRPO.md`).


## Before real training
- Replace `synthetic_schema` with TPC-H / TPC-DS / DSB (`INSTALL tpch; CALL dbgen(sf=...)`)
  and make the verify variants with `perturb()`. Use a timing scale where originals take
  ≥50 ms; the smoke-test queries take a few ms, so their speedups are mostly noise.
- Raw queries: the TPC-H/TPC-DS/DSB query sets and the Calcite rewrite benchmark used in
  the SPA and E3-Rewrite papers.
- Keep the reward's timing on dedicated CPU cores. vLLM/training are on the GPU, but other
  CPU jobs will skew latencies.

Bad outputs receive -2, while returning the original or an identical plan remains
0. Equivalent changed plans retain the speed/resource formula above. No uniform
reward offset is applied: a constant offset would cancel in GRPO group advantages.
Groups where every candidate fails still have zero relative advantage.
