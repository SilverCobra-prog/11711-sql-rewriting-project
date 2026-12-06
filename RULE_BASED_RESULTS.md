# Rule-based rewrite baselines — frozen v8

Test set: **271 OOD** (DSB 37, JOB 113, TPC-DS 99, TPC-H 22). The ID test set is excluded at the user’s request. No held-out optimized reference is supplied to generation or retrieval.

Execution order: Calcite → LearnedRewrite → LLM-R² → R-Bot. This is an expected cost order, not a measured ranking. LLM-guided systems use the user-approved Bedrock `mistral.ministral-3-14b-instruct` in `us-east-2` and must be labeled adaptations, not exact paper reproductions.

## Evaluation protocol

DuckDB 1.4.3; two threads; 12 GB memory limit; standard DuckDB optimization enabled. Exact fixture-result verification includes output column names/types, duplicate multiplicity and ordered output where required. Empty results are unverifiable. A match on one fixture is empirical evidence, not a proof for all databases.

Timing uses a warm-up and five alternating original/rewrite executions; medians form the speedup. A rewrite qualifies only when speedup is **strictly greater than 1.1× in both independent timing rounds**. Each equivalence/timing phase has a 300-second limit; fixture setup has a 120-second limit. Generation has a 60-second JVM-response cap. Generation and measurement run separately.

All queries remain in the denominator. Unsupported SQL, failures, unverified rewrites and unchanged copies use the original at 1× in the fallback geomean. Verified slowdowns remain slowdowns; this metric does not select winners using test latency. Strict output-schema failures are retained without manual repairs.

Schema conversion retains column types and omits keys/constraints consistently. Existing database cardinalities come from DuckDB catalog estimates; ID fixtures use a zero-row schema and an explicit unknown-cardinality default of 1,000 for cost-based search. Data is materialized normally for verification and timing.

## Results

| Baseline | Set | Evaluated | Verified changed + timed | >1.1× twice | Geomean (verified changed) | Geomean (all, original fallback) |
|---|---|---:|---:|---:|---:|---:|
| calcite | ood_test | 271 | 178 | 4 | 0.9197× | 0.9465× |
| learned | Cancelled by user | 59/271 | — | — | — | — |
| llmr2 | ood_test | 271 | 142 | 3 | 0.9453× | 0.9709× |
| rbot | Pending/in progress | 0/271 | — | — | — | — |

### calcite: ood_test

Status counts: `below_threshold`: 173, `empty_result_unverifiable`: 17, `generation_error`: 22, `not_confirmed`: 1, `not_equivalent`: 52, `not_verified`: 2, `qualified`: 4.

### llmr2: ood_test

Status counts: `below_threshold`: 131, `empty_result_unverifiable`: 33, `equivalence_timeout`: 3, `generation_error`: 54, `not_confirmed`: 8, `not_equivalent`: 38, `not_verified`: 1, `qualified`: 3.

## Implementation and provenance

- **Calcite heuristic:** upstream R-Bot Calcite engine, alphabetically ordered 37 `NORMAL_RULES`, one rewrite round, plus its released semijoin cleanup and prune-empty steps. This is a specified heuristic baseline, not a claim to enable every Calcite rule.
- **LearnedRewrite:** released standalone Java MCTS demo, budget 20, exploration 0.1, one search worker, seven operator rule groups, released Calcite internal cost. This does not reproduce the paper’s learned PostgreSQL cost estimator. Upstream Java tie-breaking is unseeded.
- **LLM-R² (SentBERT, Bedrock adaptation):** released `method=sentbert` retrieval, MiniLM-L6-v2 CPU embeddings, one nearest public demonstration from the corresponding dataset pool (TPC-DS uses DSB), released rule-selection prompt and sequential Hep rule application. Bedrock Ministral replaces GPT-3.5-Turbo. Public demonstration originals matching held-out literal-normalized SQL ASTs are excluded. Rewritten reference SQL is not provided to the model. This does not claim full template disjointness or unknown pretraining disjointness. The public contrastive weights are incompatible with the public encoder (missing `mlp_c`/`fc1`/`fc2`, unexpected `ffn` layers), so that selector is not used; this is the released SentBERT variant rather than the paper’s full contrastive system.
- **R-Bot:** pending; results are not inferred from other baselines.

Pinned source commits, runtime JAR checksums and removed stale signature metadata are recorded in [sources.json](benchmarks/rule_baselines/v8/sources.json). No Java bytecode is modified. Each baseline directory contains generation and evaluation JSONL journals, exact input hashes, and run settings.

Sources: [Calcite](https://calcite.apache.org/), [LearnedRewrite](https://github.com/XuanheZhou/LearnedRewrite), [LLM-R²](https://github.com/DAMO-NLP-SG/LLM-R2), [R-Bot](https://github.com/curtis-sun/LLM4Rewrite).

## Reproduce

```sh
python scripts/prepare_rule_baselines.py --root /private/tmp/sql-rule-baselines
python scripts/run_rule_baselines.py --baseline calcite --phase generate \
  --jar /private/tmp/sql-rule-baselines/rbot-calcite-runtime.jar
python scripts/run_rule_baselines.py --baseline calcite --phase evaluate \
  --jar /private/tmp/sql-rule-baselines/rbot-calcite-runtime.jar
python scripts/report_rule_baselines.py
```

Use an isolated environment with `duckdb==1.4.3` and `JPype1` and Java >=11. Replace `calcite` with `learned` and use `learned-runtime.jar` for the MCTS baseline. Journals resume by query ID and validate input hashes.
