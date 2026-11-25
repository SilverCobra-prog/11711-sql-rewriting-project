# Explicit retry of the interrupted zero-shot request

On November 25, 2026, the user requested a retry of the one interrupted
request from the completed Colab zero-shot pass.

The request is **query index 24**, DSB
`multi_block_queries/query039.tpl`, request key
`b441ca06bbfcccc1f67495d5d0e8d393dcb72520cd39dc5ba862d6f44663f5c5`.
Its original attempt began at `2026-11-25T19:34:41.291520+00:00` on the
Tesla T4. The worker was stopped during migration to the A100. The saved
intent records 14.468 seconds and no completed output; this was an
inference interruption, not a DuckDB query execution error.

The original response remains unchanged in the frozen first-pass results.
This explicit retry is **attempt 2**, still zero-shot: the exact original
prompt, model revision, NF4 double quantization, FP16 computation, greedy
decoding, disabled thinking, and 8,192-token output budget are retained.
The model receives no SQL execution results or correctness feedback.
An A100 Colab runtime runs this one request with Transformers and is
automatically released by `colab run` afterward. No other query is retried.

The collector, [`collect_colab_interruption_retry.py`](../scripts/collect_colab_interruption_retry.py),
checks provenance, validates the returned SQL through the existing parser,
and stores the retry separately as
`qwen35_9b_colab_nf4_interruption_retry.json`. On a valid response it also
saves `rewrites/qwen35_9b_colab_retry_000024.sql`.
Neither the original interruption nor the main benchmark CSV is silently
replaced. The retry completed inference in **40.691 seconds**, producing
457 tokens, but was rejected: the original has **two result-producing
SELECT statements**, while the response contains only one. The second
statement, which adds `inv1.cov > 1.5`, was omitted. This is recorded as
`invalid_generation`, not a successful rewrite or an execution timeout.

The raw response is preserved in
`rewrites/qwen35_9b_colab_retry_000024.invalid.sql`, the JSON receipt, and
`qwen35_9b_colab_nf4_interruption_retry.csv`. No performance improvement
or loaded-data equivalence is claimed. The queued supplementary evaluator
was canceled because there is no valid candidate to benchmark; the main
benchmark continues independently. No further response was generated or
repaired. Colab automatically released the A100 after this attempt.

The local operator artifacts under ignored
`results/colab-cli-a100/` contain the exact executable retry bootstrap,
CLI log, and collector log. The original interruption record and exact
request are also copied into the original run's `retry-interrupted/`
directory before provisioning.
