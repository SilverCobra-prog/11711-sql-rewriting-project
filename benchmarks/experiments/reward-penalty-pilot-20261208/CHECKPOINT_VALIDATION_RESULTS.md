# Final GRPO checkpoint validation

Frozen v8 validation: 100 queries per saved checkpoint (93 SQLStorm, 7 DuckDB). One greedy trajectory per query, up to three iterative rewrites with original EXPLAIN ANALYZE; no training.

| Model | Equivalence Rate | # faster (of equivalent) | # slower (of equivalent) | # faster more than 1.1x | Median speedup | Geometric mean speedup | Total time reduction |
|---|---:|---:|---:|---:|---:|---:|---:|
| Ministral GRPO 200 training queries | pending (0/100) | pending | pending | pending | pending | pending | pending |
| Ministral GRPO 400 training queries | pending (0/100) | pending | pending | pending | pending | pending | pending |
| Ministral GRPO 600 training queries | pending (0/100) | pending | pending | pending | pending | pending | pending |
| Ministral GRPO 740 training queries | pending (0/100) | pending | pending | pending | pending | pending | pending |

## Measurement definitions

- Equivalence uses exact SQL identity or strict execution comparison, preserving output columns/types, duplicates, NULLs and specified ordering. Changed rewrites matching only empty results are unverified.
- Timings use warm-up and five alternating original/rewrite executions; speedups use medians. Gains above 1.1x require a second independent round above 1.1x.
- Median and geometric mean include timed equivalent outputs; unchanged SQL is neutral at 1.0x.
- Each verified changed query is retimed against its original in the same paired measurement. Fallback cases use the shared original-only measurements.
- Total time reduction = 100 × (1 − sum(policy latency) / sum(original latency)). This is computed from execution times, not from mean speedups. Failed/unverified rewrites and copies fall back to the original; verified slower rewrites remain slower. Generation and verification overhead are excluded.
- Every model has the same 100-query denominator. Missing original timings are disclosed below rather than silently assigned a latency.

| Model | Completed cases | Timed equivalent | Total-time coverage | Original total (ms) | Policy total (ms) |
|---|---:|---:|---:|---:|---:|
| queries-000200 | 0/100 | 0/0 | 0/100 | 0.000 | 0.000 |
| queries-000400 | 0/100 | 0/0 | 0/100 | 0.000 | 0.000 |
| queries-000600 | 0/100 | 0/0 | 0/100 | 0.000 | 0.000 |
| queries-000740 | 0/100 | 0/0 | 0/100 | 0.000 | 0.000 |
