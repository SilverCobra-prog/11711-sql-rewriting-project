# Iterative SQL rewrite GRPO

The separate `scripts/train_iterative_grpo.py` run gives the model the original SQL
and its DuckDB `EXPLAIN ANALYZE`, then allows up to three sequential candidate
rewrites. The model can profile each candidate and check its results on the dev
database; it should use that feedback when producing the next candidate. Only the
final submission receives a GRPO reward.

The iterative environment is isolated in `IterativeRewriteEnv`. Existing GRPO
experiments keep their previous reward settings. In this run, a semantically valid
final SQL whose parsed AST matches the original receives exactly `-1`; one whose
DuckDB physical plan matches the original also receives exactly `-1`. Invalid,
incomplete, inequivalent, timed out, or uninspected final SQL receives `-2`.
Otherwise the existing speed and resource score is used, with its `0.10` correct
answer bonus.

The worker reads `benchmarks/splits/v7/train.jsonl` and verifies its checksum,
then checks the selected tasks against the v7 OOD test split. The current reward
environment can build and verify TPC-H/TPC-DS databases, so it selects those
SQLStorm rows from v7; it does not yet train on the JOB, StackOverflow, or DuckDB
benchmark rows. By default it prepares 200 timing-eligible prompts for 50
optimizer steps, with four prompts and four completions per optimizer step. It
uses the pinned Qwen3.5-9B checkpoint with BF16 weights and LoRA. The original
plan context, prepared prompt pool, final rewards, and run receipt are saved with
the experiment artifacts.

Run the worker under a distributed launcher. All ranks must use the same task pool
and original plan context; the worker selects those on rank zero and broadcasts
them before training. Candidate databases are local to each rank. The training
worker is configured for Transformers generation (`use_vllm=False`); it does not
claim a measured vLLM speedup.
