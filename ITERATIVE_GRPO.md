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
then checks the selected tasks against the v7 OOD test and validation splits. The current reward
environment can build and verify TPC-H/TPC-DS databases, so it selects those
SQLStorm rows from v7; it does not yet train on the JOB, StackOverflow, or DuckDB
benchmark rows. By default it prepares 200 timing-eligible prompts for 50
optimizer steps, with four prompts and four completions per optimizer step. It
continues the pinned Ministral 3 14B checkpoint from the verified `sftall` LoRA
adapter (all 244 verified pairs from the 300 Effi-SQL queries), with BF16 base
weights and a trainable adapter. The original
plan context, prepared prompt pool, final rewards, and run receipt are saved with
the experiment artifacts.

Run the worker under a distributed launcher. All ranks must use the same task pool
and original plan context; the worker selects those on rank zero and broadcasts
them before training. Candidate databases are local to each rank. The training
worker is configured for Transformers generation (`use_vllm=False`); it does not
claim a measured vLLM speedup.

Launch on Modal with eight RTX PRO 6000 GPUs in one container:

```sh
modal run --detach scripts/modal_iterative_grpo.py --max-steps 50 --train-hours 8
```

The launcher first verifies adapter SHA-256, tool schemas and response parsing on
CPU. Training uses the supplied `sftall/adapter` directory, and saves checkpoints
and logs in the `sql-rewriting-iterative-grpo-artifacts` Modal Volume. The eight-hour
training limit is checked at optimizer boundaries, so an in-flight step may run
past it. A failed startup must not be reported as completed training.

Adapter checkpoints are retained every 200 completed training prompts (50 optimizer
steps with the current batch). The four sampled GRPO trajectories per prompt do
not count as four separate training prompts. Each checkpoint has a
`completed_queries.json` receipt and is committed to the artifact Volume as soon
as it is complete, so it can be loaded on the pinned base for validation on the
100 held-out v7 validation queries. Checkpoints are not rotated away. The default
50-step run reaches one 200-prompt milestone; the final adapter is also saved.

Queue automatic final evaluation separately:

```sh
modal run --detach scripts/modal_grpo_test.py
```

The CPU coordinator waits for the completed training run's receipt and final adapter.
It then uses one A100 to merge the adapter and generate one greedy SQL rewrite
per query with the existing SFT evaluation prompt, without tool feedback. It uses
the 271 v7 OOD test queries (Effi-SQL excluded), not validation. DuckDB evaluation
runs on CPU using the frozen benchmark databases: exact result comparison,
five alternating paired timing repetitions, and a confirmation round for first
round speedups above 1.1x. The report includes correctness/coverage, confirmed
improvements, and geometric mean speedup with original-query fallback for failed
or unverified rewrites. These are SQL execution speedups; model generation time
is recorded separately. Test scores do not select or change the RL checkpoint.
Results are saved under `ministral-sftall-iterative-grpo-a100-v1/test/` in the
artifact Volume, including `evaluation_summary.json`.
