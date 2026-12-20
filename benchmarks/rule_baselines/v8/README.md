# Rule-based SQL rewrites

We evaluated rewrites on the [v8 out-of-distribution test set](../../splits/v8/README.md).
It contains 113 JOB, 99 TPC-DS, 37 DSB and 22 TPC-H queries. Generation and
retrieval had no access to held-out reference rewrites. The LLM-R² adaptation
used Ministral 3 14B on Bedrock in `us-east-2`.

## Results

<!-- results:start -->

| Baseline | Evaluated | Verified changes timed | >1.1× twice | Geomean (verified changes) | Geomean (all queries) |
|---|---:|---:|---:|---:|---:|
| Calcite | 271/271 | 178 | 4 | 0.9197× | 0.9465× |
| LearnedRewrite | 59/271 (stopped) | — | — | — | — |
| LLM-R² | 271/271 | 142 | 3 | 0.9453× | 0.9709× |
| R-Bot | 0/271 | — | — | — | — |

**Calcite** — 173 `below_threshold`, 17 `empty_result_unverifiable`, 22 `generation_error`, 1 `not_confirmed`, 52 `not_equivalent`, 2 `not_verified`, 4 `qualified`.

**LLM-R²** — 131 `below_threshold`, 33 `empty_result_unverifiable`, 3 `equivalence_timeout`, 54 `generation_error`, 8 `not_confirmed`, 38 `not_equivalent`, 1 `not_verified`, 3 `qualified`.

<!-- results:end -->

## Evaluation protocol

We ran DuckDB 1.4.3 with two threads, a 12 GB memory limit and the default
optimizer. Original and rewritten results had to match on column names,
types, rows, duplicate counts and any required ordering. We marked empty
results as unverifiable. A match only establishes agreement on this fixture.

After a warm-up, we alternated five executions of each query and compared
median runtimes. A rewrite qualified if it exceeded **1.1× in two independent
rounds**. Fixture setup had a 120-second limit, JVM responses had a 60-second
limit and each verification or timing phase had a 300-second limit. Generation
ran separately from measurement.

The last column includes all 271 queries. Unsupported SQL, failures, unverified
rewrites and unchanged queries count as 1×. Verified slowdowns count at their
measured speed. Schema mismatches were left as failures.

Schema conversion preserves column types and omits constraints. We use DuckDB
catalog estimates for cardinalities. For ID fixtures the cost model defaults
to 1,000 rows when only an empty schema is available. Verification and timing
use the populated tables.

## Implementation and provenance

- **Calcite heuristic:** upstream R-Bot Calcite engine, alphabetically ordered 37 `NORMAL_RULES`, one rewrite round, plus its released semijoin cleanup and prune-empty steps. This is a specified heuristic baseline, not a claim to enable every Calcite rule.
- **LearnedRewrite:** released standalone Java MCTS demo, budget 20, exploration 0.1, one search worker, seven operator rule groups, released Calcite internal cost. This does not reproduce the paper’s learned PostgreSQL cost estimator. Upstream Java tie-breaking is unseeded.
- **LLM-R² (SentBERT, Bedrock adaptation):** released `method=sentbert` retrieval, MiniLM-L6-v2 CPU embeddings, one nearest public demonstration from the corresponding dataset pool (TPC-DS uses DSB), released rule-selection prompt and sequential Hep rule application. Bedrock Ministral replaces GPT-3.5-Turbo. Public demonstration originals matching held-out literal-normalized SQL ASTs are excluded. Rewritten reference SQL is not provided to the model. This does not claim full template disjointness or unknown pretraining disjointness. The public contrastive weights are incompatible with the public encoder (missing `mlp_c`/`fc1`/`fc2`, unexpected `ffn` layers), so that selector is not used; this is the released SentBERT variant rather than the paper’s full contrastive system.

Pinned source commits, runtime JAR checksums and removed stale signature metadata are recorded in [sources.json](sources.json). No Java bytecode is modified. Each baseline directory contains generation and evaluation JSONL journals, exact input hashes, and run settings.

Sources: [Calcite](https://calcite.apache.org/), [LearnedRewrite](https://github.com/XuanheZhou/LearnedRewrite), [LLM-R²](https://github.com/DAMO-NLP-SG/LLM-R2), [R-Bot](https://github.com/curtis-sun/LLM4Rewrite).

## Reproduce

Run these commands from the repository root after [setting up the databases](../../BENCHMARKING.md).

```sh
python scripts/prepare_rule_baselines.py --root /tmp/sql-rule-baselines
python scripts/run_rule_baselines.py --baseline calcite --phase generate \
  --jar /tmp/sql-rule-baselines/rbot-calcite-runtime.jar
python scripts/run_rule_baselines.py --baseline calcite --phase evaluate \
  --jar /tmp/sql-rule-baselines/rbot-calcite-runtime.jar
python scripts/report_rule_baselines.py
```

Use an isolated environment with `duckdb==1.4.3` and `JPype1` and Java >=11. Replace `calcite` with `learned` and use `learned-runtime.jar` for the MCTS baseline. Journals resume by query ID and validate input hashes.
