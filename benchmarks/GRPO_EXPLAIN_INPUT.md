# GRPO: original DuckDB EXPLAIN ANALYZE input

The next experiment is `qwen35-9b-colab-nf4-grpo3-v3-explain-test-v1`.
Its only modeling change from v3 is adding the original query's DuckDB
`EXPLAIN ANALYZE` output to the rewrite prompt. This is actual text output,
including the physical operators, observed row counts and operator timings.
No schema section, demonstrations, candidate feedback, supervised initialization,
or probability-gated reward shaping is added.

The reward remains v3: unchanged AST/plan 0; invalid, incomplete, incorrect or
timed-out candidates −2; equivalent changed plans retain the speed/resource
reward. Model, quantization, three candidates per prompt, optimizer, learning
rate, token budgets, data split and performance/equivalence checks are unchanged.
The new experiment name keeps older SQL-only outputs and adapters separate.

## Training

Before model loading and rollouts, each selected training original is executed
with `EXPLAIN ANALYZE` on its schema's **dev database**. Verification and timing
databases remain reserved for rewards. Full text and checksums are frozen in
`train_explain_analyze.jsonl` and reused on resume, so timing noise does not
change an interrupted experiment's prompts. A profiling failure aborts training;
it does not silently remove a query or substitute a SQL-only input.

The existing 4,096-token training rollout budget is checked before model loading.
Only analysis text is bounded at 10,000 characters, with an explicit truncation
marker; input SQL is complete. Training analysis text is further bounded using the released tokenizer to fit
the unchanged context budget, with an explicit truncation marker. Exact messages
are frozen in `train_prompt_inputs.jsonl`; SQL is never truncated. If SQL alone
cannot fit, preflight fails. A representative GPU pilot is
still required to establish memory fit and throughput.

## Frozen test inputs on the baseline Mac

Collect the original queries' analyses using the existing baseline databases and
fixture setup, sequentially in isolated processes, **before model generation**:

```bash
uv run --with duckdb==1.4.3 --with boto3 --with 'botocore[crt]' --with tokenizers \
  python scripts/grpo_explain.py \
  --output benchmarks/grpo/explain-v1/test_explain_analyze.jsonl
```

The collector resumes an append-only journal. It applies a 300-second per-query
collection deadline and records an explicit unavailable message for failures or
timeouts, retaining the entire test population. Exact duplicate SQL reuses the
first analysis. Full text is saved; only the text presented to the model is
bounded. This is additional profiling work, not a benchmark measurement.

Run `python scripts/build_grpo_notebook.py` **after** collecting all test inputs.
The controller bundles the frozen context and checks full manifest coverage
before allocating a GPU for a training-plus-test run. A training-only pilot does
not require test context. Test preparation copies context into the run archive;
request keys include the full prompt and adapter, and receipts record its hash.
Only original-query information is included; no candidate or reference answer
is exposed. Test context is not loaded into the training dataset or reward.

All previous test SQL, splits and zero-shot/few-shot results remain intact.
This is a new information condition, so comparisons must label it as
EXPLAIN-ANALYZE-assisted rather than SQL-only zero-shot.

## Status

CPU tests exercise real DuckDB EXPLAIN ANALYZE, saved-context validation,
duplicate reuse and prompt construction. No new GPU training has been started.
Full test-context collection and a GPU memory/throughput pilot remain necessary.
The previously observed vLLM live-weight synchronization failure is independent
of this input change; this change does not claim to fix it.
