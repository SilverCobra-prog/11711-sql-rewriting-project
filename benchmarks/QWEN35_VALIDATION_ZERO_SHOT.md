# Qwen3.5-9B zero-shot on the v7 validation set

Qwen3.5-9B run zero-shot on the 100 held-out v7 validation queries (93 SQLStorm,
7 DuckDB), scored exactly like the Ministral `val_base` run in
[MINISTRAL_SFT.md](MINISTRAL_SFT.md), so the two models can be compared on validation.
Validation is used only to compare models; nothing here was trained on.

## Protocol

Same as the Qwen zero-shot test run ([QWEN35_COLAB_ZERO_SHOT.md](QWEN35_COLAB_ZERO_SHOT.md)):
`Qwen/Qwen3.5-9B` at revision `c202236235762e1c871ad0ccb60c8ee5ba337b9a`, bitsandbytes NF4
with double quantization and FP16 compute, the unchanged zero-shot instruction
([ZERO_SHOT_PROMPT.md](ZERO_SHOT_PROMPT.md)), `enable_thinking=False`, greedy, at most 8,192
new tokens, one candidate per query, no schema, plans, timings or feedback.

Generation ran with `transformers.generate` on a local RTX 4060 Laptop GPU (8 GB), without
the optional `causal_conv1d` / `flash-linear-attention` kernels (the reference PyTorch
fallbacks were used, as in the first part of the test run). Every response stopped on its
own; the longest prompt was 2,726 tokens. Inputs are
`benchmarks/sft/ministral_effi/eval_golden_val100.jsonl`, checked against
`splits/v7/validation.jsonl`.

Scoring is `scripts/evaluate_ministral_sft.py`: exact result equivalence on the benchmark
fixture, then paired timing (warm-up plus 5 alternating runs, medians), with a second round
for anything above 1.1x.

## Results

| | Qwen3.5-9B | Ministral 3 14B (`val_base`) |
| --- | ---: | ---: |
| Equivalent rewrites (changed SQL) | 21 | **48** |
| Faster than 1.1x in both rounds | 5 | **9** |
| Faster in round 1, not confirmed | 1 | 5 |
| Below the 1.1x threshold | 15 | 34 |
| Unchanged copies of the input | **46** | 2 |
| Not equivalent | 9 | 21 |
| Empty result, cannot judge | 9 | 16 |
| Could not be verified (binder/catalog errors) | 14 | 12 |
| Unparseable SQL | 1 | 1 |
| Speedup, equivalent rewrites (geometric mean) | 1.088x | 1.083x |
| Speedup, equivalent rewrites (median) | 0.996x | 1.007x |
| Speedup, every query (failures and copies = 1.0x) | 1.018x | 1.039x |

Qwen copies the input on almost half the queries and produces fewer than half as many
equivalent rewrites; its equivalent rewrites are about as fast as Ministral's.

Older zero-shot result CSVs (`qwen35_9b_colab_nf4_*`, `ministral_14b_*`) count an unchanged
copy as `equivalent`. On the 271 non-Effi-SQL OOD test queries, 40 of Qwen's 143 equivalent
results are copies (whitespace/case-normalized), so it has 103 equivalent rewrites (38.0%),
level with Ministral's 102 (37.6%, no copies).

## Total time reduction

`evaluate_ministral_sft.py` stores only speedup ratios, so every equivalent rewrite of both
models was re-timed in one session on the same laptop with the same harness
(`scripts/retime_equivalent_rewrites.py`, output `qwen35_val_zero_shot/retime_equivalent.jsonl`).
Reduction is `100 * (original total - rewrite total) / original total` over each model's own
equivalent rewrites.

| | Qwen3.5-9B | Ministral 3 14B |
| --- | ---: | ---: |
| Equivalent rewrites timed | 21 | 48 |
| Original total -> rewrite total | 19,340 -> 19,600 ms | 24,120 -> 24,013 ms |
| Total time reduction | -1.3% | +0.4% |
| Without query 3719 | +14.6% | +4.5% |

Query 3719 (about 18 s) is in both models' equivalent sets and makes up 95% (Qwen) and 75%
(Ministral) of the original totals. The two totals cover different query sets.

Re-timing moved the speedups noticeably (geometric mean: Qwen 1.088x -> 1.101x, Ministral
1.083x -> 1.119x; faster/slower counts: Qwen 10/11 -> 15/6, Ministral 24/24 -> 29/19). Many
rewrites are within noise of 1.0x, which is why "faster" requires 1.1x in two rounds.

## Caveats

- Serving differs: Qwen used transformers with NF4 on a laptop GPU; Ministral `val_base`
  used vLLM with FP8 on a Colab L4. The prompt and greedy decoding are the same.
- 100 queries and one greedy sample per model; counts such as 5 against 9 are small.
- Equivalence is on the loaded fixture data, not a proof for all databases.

## Files

`benchmarks/qwen35_val_zero_shot/`: `responses.jsonl` and `responses.receipt.json`
(generation), `evaluation.jsonl` and `evaluation_summary.json` (scoring),
`retime_equivalent.jsonl` (re-timed original and rewrite medians for both models).

```sh
python scripts/qwen_val_generate.py --out benchmarks/results/qwen35-9b-val/val_qwen_zeroshot
uv run scripts/evaluate_ministral_sft.py --results benchmarks/results/qwen35-9b-val --experiments val_qwen_zeroshot
```
