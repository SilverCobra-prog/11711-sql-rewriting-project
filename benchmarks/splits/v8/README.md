# Dataset split v8: compute-budget cutoff

The final RL model is **checkpoint 185**, trained on the first **740 v7 golden
queries** in the frozen training order. The remaining **35 golden queries** move
from training to a separate **in-distribution test set**. v7 remains frozen so the
training run, its query ledgers, and its checkpoint checksums remain reproducible.

| Partition | Queries |
| --- | ---: |
| Training pool | 4988 |
| Golden training subset (used by this RL run) | 740 |
| Silver training subset (not used by this RL run) | 4248 |
| Validation | 100 |
| In-distribution test | 35 |
| Out-of-distribution test | 271 |

`id_test.jsonl` contains original SQL only. `id_test.references.jsonl` preserves
verified rewrites as evaluation references; never expose them in a model prompt.
`test.jsonl` and `ood_test.jsonl` remain the same 271 OOD queries, without Effi-SQL.
Report ID and OOD results separately. `execution_tasks.jsonl` retains their fixtures.

This ID set was selected **after training began**, by truncating the original
ordered golden pool for a compute budget, rather than by a prespecified random
split. Its queries have no gradient updates in checkpoint 185; later discarded updates
may have processed some of them. Related SQL
templates/schemas may occur in training. Do not present it as a prespecified,
family-isolated holdout. Historical golden-addition logs contain these rows and
are evidence only; training membership is defined by this version's manifests.

`rl_training_cutoff.json` records the stopped App, exact checkpoint and cumulative
740 trained query IDs. The earlier 200/400 checkpoints and local download receipts
continue to use their original v7 identities.
