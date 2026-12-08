> **Final model:** The user finalized this run at **checkpoint 185 / 740 queries**.
> **No further training.** The remaining 35 golden queries are ID test in v8.
> See [RL_CHECKPOINT_185.md](RL_CHECKPOINT_185.md) for canonical weights, counts and provenance.
> The full 194-update configuration below is retained as historical run documentation.

> **Tool-call replay (fixed after checkpoint 185).**
>
> - **The bug:** the training tokenizer's only response anchor was `[/INST]`. So every
>   post-tool turn re-parsed, and TRL re-executed, every earlier tool call in the rollout.
> - **The fix:** `train_iterative_grpo.iterative_tokenizer()` now anchors on `[/INST]` or
>   `[/TOOL_RESULTS]`.
> - **Checked by:** `scripts/check_tool_call_parsing.py`.
> - **Scope:** checkpoint 185 was trained with the replay.
>
> See [RL_PENALTY_SWEEP.md](RL_PENALTY_SWEEP.md) for details and the follow-up penalty sweep.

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

The worker uses all **775 v7 golden training queries**: 706 SQLStorm and 69 DuckDB
benchmark queries. It verifies split membership and excludes validation/test rows.
Only original SQL and measured original-query context reach the policy; golden
reference rewrites and review evidence are never supplied to generation or reward.

Training starts from the pinned Ministral 3 14B base checkpoint with a fresh,
zero-delta LoRA adapter (rank 16, alpha 32, seed 0). No SFT adapter or SFT-trained
weights are loaded. Base weights stay in BF16; RL updates only the fresh adapter. Rollouts use TRL's
colocated vLLM engine with tensor parallel size 1 on each of eight RTX PRO 6000 GPUs,
a 40,960-token context limit, and engine sleep between generation and training.
The base checkpoint path is pinned for both Transformers and vLLM. A separate
one-GPU probe measures generation throughput and audits the actual loaded Q
projection before and after changing the adapter; its receipt is not a full-run
training speed benchmark.

```sh
modal run --detach scripts/modal_iterative_grpo.py
```

Required databases and DuckDB fixtures are built on CPU in isolated subprocesses.
Completed setup is cached in `sql-rewriting-grpo-golden-data`; failed tasks are
reported rather than silently excluded. Advance original-query execution checks
are skipped. Original `EXPLAIN ANALYZE` context is computed when a query enters its
training episode if it was not already cached. Exact result comparisons use disk
storage, and timing drains results instead of materializing them in Python memory.
Candidate verification has a cumulative 60-second SQL execution budget per comparison
(across execution and result fetching). Timed-out candidates remain unverified and
immediately end their trajectory with the existing -2 failure reward, including
when the first candidate times out in check_results. No further SQL tool calls or
model generations are run for that trajectory. Other trajectories continue. Original-query execution
is not charged to that candidate budget.
Correctness is checked on the frozen benchmark fixture, not on independent datasets;
matching that fixture is not proof of equivalence on all data.

There are four prompts per optimizer update and four sampled trajectories per
prompt. The 775-query pass takes **194 updates**, with one explicit repeat
prompts filling the final batch. No golden original is dropped. Weights and
optimizer checkpoints are retained after 200, 400, and 600 completed prompts,
and the final adapter after 775. Recovery checkpoints are also saved after the
first update and every five updates, keeping the newest two recovery points. Each milestone has a `completed_queries.json`
receipt and is committed to the artifact Volume when complete. Use the 100-query
v7 validation split to validate checkpoints; reserve test for final reporting.

A training container runs for up to 22 training hours per segment. At an optimizer
boundary it saves a resumable checkpoint and submits the next segment if the full
pass is incomplete. The final `grpo_training.json` is written only when all 194
updates are complete; earlier segments write `grpo_progress.json`.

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
Results are saved under `ministral-base-iterative-grpo-golden-v3/test/` in the
artifact Volume, including `evaluation_summary.json`.

The local `org.sqlrewrite.grpo-checkpoint-download` launchd job checks the artifact
Volume every minute. It downloads the 200/400/600-query milestones and final
775-query checkpoint to `benchmarks/results/ministral-base-iterative-grpo-golden-v3-downloaded/`.
Each directory includes optimizer/scheduler/RNG state, SHA-256 download receipts,
and `trained_queries.json` listing the exact original query indices and hashes in
that interval and cumulatively. The final test summary is collected too. The Mac
must be awake and online; missed milestones are downloaded on a later poll.

```sh
python scripts/download_grpo_checkpoints.py --once
```

## SQL wall-clock budget (staged for next worker resume)

The next worker launch uses a cumulative **300-second wall-clock budget per
trajectory**, covering original analysis, candidate profiling, exact result checks
(including Python encoding and SQLite), and final reward timing/profiling. A
persistent CPU subprocess performs these operations; the parent kills it when its
remaining budget expires, records `sql_wall_timeout`, and awards -2. Each reset
gets a new budget. Time between calls, including model generation, is excluded;
CPU worker startup and RPC overhead count. The 60-second rewrite-verification
execution cap still applies inside this total budget. This is not an update-wide
limit. The current running job is unchanged; activate on its next normal resume.
