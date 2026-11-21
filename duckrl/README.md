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
no submission / not one SELECT / doesn't bind   -1
wrong result on dev or any verify DB            -1
same AST as original (cosmetic edit)             0
rewrite times out (3x original + 0.5s)          -1
equivalent                                       tanh(max(0,|ln S| - ln 1.1) * sign(ln S) / ln 2)
```
S = original latency / rewrite latency. Within ±10% scores 0; 2× faster gives about +0.6,
and the curve is continuous at the edges of the neutral band. Submitting the original
unchanged scores 0, so it is always a safe fallback.

## Before real training
- Replace `synthetic_schema` with TPC-H / TPC-DS / DSB (`INSTALL tpch; CALL dbgen(sf=...)`)
  and make the verify variants with `perturb()`. Use a timing scale where originals take
  ≥50 ms; the smoke-test queries take a few ms, so their speedups are mostly noise.
- Raw queries: the TPC-H/TPC-DS/DSB query sets and the Calcite rewrite benchmark used in
  the SPA and E3-Rewrite papers.
- Keep the reward's timing on dedicated CPU cores. vLLM/training are on the GPU, but other
  CPU jobs will skew latencies.
