# Reward-penalty pilot validation

Frozen v8 validation: 100 queries per final 25-update model (93 SQLStorm, 7 DuckDB). One greedy trajectory per query, up to three iterative rewrites with original EXPLAIN ANALYZE; no training.

| Model | Equivalence Rate | # faster (of equivalent) | # slower (of equivalent) | # faster more than 1.1x | Median speedup | Geometric mean speedup | Total time reduction |
|---|---:|---:|---:|---:|---:|---:|---:|
| Ministral GRPO penalty −0.5 | 53.0% (53/100) | 20 | 6 | 10 | 1.000x | 1.145x | 0.26% |
| Ministral GRPO penalty −1.0 | 63.0% (63/100) | 20 | 8 | 14 | 1.000x | 1.237x | 0.27% |
| Ministral GRPO penalty −2.0 | 60.0% (60/100) | 20 | 2 | 11 | 1.000x | 1.136x | -0.26% |

## Measurement definitions

- Equivalence uses exact SQL identity or strict execution comparison, preserving output columns/types, duplicates, NULLs and specified ordering. Changed rewrites matching only empty results are unverified.
- Timings use warm-up and five alternating original/rewrite executions; speedups use medians. Gains above 1.1x require a second independent round above 1.1x.
- Median and geometric mean include timed equivalent outputs; unchanged SQL is neutral at 1.0x.
- Each verified changed query is retimed against its original in the same paired measurement. Fallback cases use the shared original-only measurements.
- Total time reduction = 100 × (1 − sum(policy latency) / sum(original latency)). This is computed from execution times, not from mean speedups. Failed/unverified rewrites and copies fall back to the original; verified slower rewrites remain slower. Generation and verification overhead are excluded.
- Every model has the same 100-query denominator. Missing original timings are disclosed below rather than silently assigned a latency.

| Model | Completed cases | Timed equivalent | Total-time coverage | Original total (ms) | Policy total (ms) |
|---|---:|---:|---:|---:|---:|
| same-plan-0p5 | 100/100 | 53/53 | 100/100 | 26683.324 | 26615.259 |
| same-plan-1p0 | 100/100 | 63/63 | 100/100 | 26350.740 | 26280.294 |
| same-plan-2p0 | 100/100 | 60/60 | 100/100 | 25994.743 | 26062.387 |
