# Final GRPO checkpoint validation

Frozen v8 validation: 100 queries per saved checkpoint (93 SQLStorm, 7 DuckDB). One greedy trajectory per query, up to three iterative rewrites with original EXPLAIN ANALYZE; no training.

| Model | Equivalence Rate | # faster (of equivalent) | # slower (of equivalent) | # faster more than 1.1x | Median speedup | Geometric mean speedup | Total time reduction |
|---|---:|---:|---:|---:|---:|---:|---:|
| Ministral GRPO 200 training queries | 61.0% (61/100) | 9 | 2 | 5 | 1.000x | 1.061x | 0.33% |
| Ministral GRPO 400 training queries | 61.0% (61/100) | 7 | 4 | 6 | 1.000x | 1.123x | 0.65% |
| Ministral GRPO 600 training queries | 82.0% (82/100) | 13 | 5 | 10 | 1.000x | 1.077x | 0.57% |
| Ministral GRPO 740 training queries | 82.0% (82/100) | 18 | 3 | 9 | 1.000x | 1.073x | 0.87% |

## Measurement definitions

- Equivalence uses exact SQL identity or strict execution comparison, preserving output columns/types, duplicates, NULLs and specified ordering. Changed rewrites matching only empty results are unverified.
- Timings use warm-up and five alternating original/rewrite executions; speedups use medians. Gains above 1.1x require a second independent round above 1.1x.
- Median and geometric mean include timed equivalent outputs; unchanged SQL is neutral at 1.0x.
- Each verified changed query is retimed against its original in the same paired measurement. Fallback cases use the shared original-only measurements.
- Total time reduction = 100 × (1 − sum(policy latency) / sum(original latency)). This is computed from execution times, not from mean speedups. Failed/unverified rewrites and copies fall back to the original; verified slower rewrites remain slower. Generation and verification overhead are excluded.
- Every model has the same 100-query denominator. Missing original timings are disclosed below rather than silently assigned a latency.

| Model | Completed cases | Timed equivalent | Total-time coverage | Original total (ms) | Policy total (ms) |
|---|---:|---:|---:|---:|---:|
| queries-000200 | 100/100 | 61/61 | 100/100 | 26710.577 | 26622.315 |
| queries-000400 | 100/100 | 61/61 | 100/100 | 26717.568 | 26544.065 |
| queries-000600 | 100/100 | 82/82 | 100/100 | 26690.053 | 26537.426 |
| queries-000740 | 100/100 | 82/82 | 100/100 | 26696.901 | 26465.804 |
