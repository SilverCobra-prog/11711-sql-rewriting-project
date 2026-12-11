# Context-filtered dataset split — version 3

Use v3 for new training and validation. It derives from the
[deduplicated v2](../v2/README.md), removing only training/validation queries
whose complete SQL-only prompt exceeds the configured GRPO context budget.

| Split | v2 | v3 | Removed |
| --- | ---: | ---: | ---: |
| Training | 4,190 | 4,176 | 14 |
| Validation | 534 | 532 | 2 |
| ID test | 525 | 525 | 0 |
| OOD test | 571 | 571 | 0 |
| **Total** | **5,820** | **5,804** | **16** |

All 16 removed queries are DuckDB workloads, including index 409, the Flummi
ray tracer. SQLStorm retains 3,847 training and 489 validation queries; DuckDB
retains 329 training and 43 validation queries. Test JSONL and index files are
byte-for-byte identical to v2. Query indices, SQL and original memberships are
preserved for retained rows. Historical v1/v2 data and experiments are preserved.

## Exact prompt budget

The pilot configures **5,120 total tokens**, reserving **2,048 for generation**.
The filter keeps full prompts of **3,072 tokens or fewer**, including the exact
zero-shot instruction, SQL tags, pinned Qwen3.5-9B chat template and assistant
generation prefix with thinking disabled. Token counting uses the pinned
model revision `c202236235762e1c871ad0ccb60c8ee5ba337b9a`, with tokenizer and
template checksums verified. SQL is never truncated.

This guarantees fit for the **SQL-only prompt**. Additional examples or EXPLAIN
plans consume space and require another runtime token check. The model's native
262,144-token capacity is distinct from this configured training budget.

`removed_for_context.jsonl` lists removed query IDs and measured prompt lengths.
`prompt_token_counts.jsonl` audits every v2 training/validation query, including
retained rows. `summary.json` records per-dataset counts, provenance and hashes.
`execution_tasks.jsonl` includes only retained queries. The earlier deduplication
audit files are carried forward from v2. Source paths continue to reference v1
supplemental SQL where applicable; retain the earlier split directories.

## Reproduce

```sh
uv run scripts/filter_dataset_context.py
uv run --with tokenizers==0.22.2 --with jinja2==3.1.6 python -m unittest discover -s scripts -p 'test_filter_dataset_context.py'
```

The default tokenizer path is the cached pinned tokenizer at
`benchmarks/results/qwen35-9b-zero-shot-test-v1/tokenizer.json`. Use `--tokenizer`
to supply another local copy of that exact file. `chat_template.jinja` is stored
here from the same pinned model revision for offline regeneration.

Existing experiment runners retain their historical v1 defaults. New training
consumers must select v3 explicitly and read counts from `summary.json`.
