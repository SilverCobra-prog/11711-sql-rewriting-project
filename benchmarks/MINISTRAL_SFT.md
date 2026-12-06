# Ministral 3 14B: SFT on Effi-SQL (Colab)

## Why Ministral

Of the two models with completed zero-shot runs, Ministral 3 14B (Bedrock) did
better than Qwen3.5-9B (Colab, NF4) on the 1,102 test queries both ran (v1 test
population; same instruction, temperature 0, outputs checked with the same
comparator, timings against the same stored baselines):

| | Ministral 3 14B | Qwen3.5-9B |
| --- | ---: | ---: |
| Equivalent outputs | 528 (48%) | 641 (58%) |
| Different results | 244 | 163 |
| Copies of the input | 46 | 483 |
| Geometric-mean speedup over equivalent outputs | **1.085x** | 0.762x |
| Equivalent outputs faster than 1.1x | **173** | 42 |

Qwen's higher equivalence rate comes from copying the input (44% of outputs). On
the 424 queries where both produced an equivalent rewrite, Ministral's rewrite ran
in 0.72x the time of Qwen's (geometric mean). The Qwen3.8-27B pass never reached
benchmarking. These are single-sample timings, not paired trials.

## Experiments

| Name | Training | Evaluated on |
| --- | --- | --- |
| `base` | none (control) | 271 OOD test queries outside Effi-SQL; all 300 Effi-SQL |
| `sft150` | QLoRA SFT, 150 Effi-SQL pairs | the 271; the 150 Effi-SQL queries not trained on |
| `sftall` | QLoRA SFT, all 244 Effi-SQL pairs with a DuckDB-verified target | the 271 |
| `val_base`, `val_sft150`, `val_sftall` | the same three models (adapters reused, not retrained) | the 100 v7 validation queries |

The adapter is chosen on **validation** (100 held-out golden queries, split v7), never on
the test set; the test results are reported once, for all three models.

`base` re-runs the untrained model through the same vLLM path, so the comparison
with SFT is not confounded by Bedrock's serving stack.

**Test set.** Effi-SQL is 300 of the 571 v6 OOD test queries, so after SFT on it the
held-out test is the other 271 (JOB 113, TPC-DS 99, DSB 37, TPC-H 22). No Effi-SQL
original or reference matches any of those 271 (exact, alias/quote/case-normalized,
literal-masked, or token-trigram Jaccard >= 0.4), and no family overlaps. Split v7
removes Effi-SQL from its test set, which is exactly these 271. RL trains on v7's golden
queries, which are disjoint from the test set and from validation
(`scripts/check_test_contamination.py --split v7`).

**Targets.** Effi-SQL's references were written and timed on PostgreSQL. Each was
checked against its original on DuckDB with the manual-pass rule
(`scripts/verify_effi_references.py`): exact result equivalence on the benchmark
fixture, then paired timing. References that use PostgreSQL-only syntax or differ
only in output names/types were translated to DuckDB by hand and checked the same
way (`benchmarks/sft/effi_sql_duckdb_translations.jsonl`); queries with no
equivalent target, or whose target is clearly slower (< 1/1.1x), are left out.
`scripts/build_ministral_sft_data.py` writes the files and `manifest.json`.

Result of the DuckDB check (`benchmarks/sft/effi_sql_references_duckdb.jsonl`):

| Effi-SQL queries | Count |
| --- | ---: |
| Reference equivalent on DuckDB as written | 229 |
| Fixed by a DuckDB translation (names/types, `TO_CHAR`, `ctid`, `LIKE ANY`, `~`, missing rows) | 40 attempted, 38 equivalent |
| Original itself fails on DuckDB (no output to compare) | 14 |
| Unverifiable: ORDER BY ties, LIMIT without ORDER BY, empty output, time-zone dependent | 19 |
| **Usable targets** (equivalent and not slower than 1/1.1x) | **244** (209 references, 35 translations; 149 above 1.1x in both rounds; median 1.27x) |
| Left out: equivalent but clearly slower on DuckDB | 23 |

So `sft150` draws 150 of the 244 (seed 11711) and is also evaluated on the other 150
Effi-SQL originals; `sftall` trains on all 244.

Caveat: some Effi-SQL references are equivalent only under keys the schema does not
declare (for example `COUNT(*)` for `COUNT(DISTINCT snapkey)`, or dropping an
`EXISTS` on a foreign key). They pass the exact check on the fixture, and the
translations keep the reference's logic, but they conflict with the prompt's "do not
assume schema constraints". No SFT text matches any of the 271 test queries (highest
token-trigram similarity 0.17).

## Model and training

- `mistralai/Ministral-3-14B-Instruct-2512-BF16` at revision
  `e4cc03482199411cf0051723b3303e2c6a93c8b6` (Apache-2.0), the BF16 release of the
  model Bedrock serves.
- Prompt: the exact zero-shot instruction and `<sql>` block, in Mistral's instruct
  format **without a system prompt** (`<s>[INST]...[/INST]`, completion `...</s>`).
  The HF chat template would add a long default system prompt with today's date;
  the Bedrock request had none.
- **QLoRA**: the frozen base is loaded in 4-bit NF4 with double quantization and BF16
  compute (bitsandbytes); the output head stays unquantized (the unused vision tower is 4-bit too). LoRA
  r=16, alpha=32, dropout 0.05 (adapters in FP32) on the 280 language-model projections
  (q, k, v, o, gate, up, down), 3 epochs, lr 1e-4 cosine with 5% warm-up, effective
  batch 8, loss on the completion only, gradient checkpointing, seed 11711.
- The adapter is merged into the **BF16** base checkpoint's own safetensors shards (same
  tensor names; the usual way to deploy a QLoRA adapter), and vLLM serves base and SFT
  models identically: greedy, at most 8,192 new tokens, as in the zero-shot pass. On an
  A100 they are served in BF16; on an L4 (24 GB) every experiment is served with FP8
  weights, so the experiments stay comparable with each other but not exactly with
  the Bedrock zero-shot numbers.
- Stack: vLLM 0.34.0, torch 2.14.0, transformers 5.22.2, PEFT 0.21.3, bitsandbytes 0.50.2
  (the versions the GRPO runs used on Colab A100).

## Running

```sh
python scripts/build_ministral_sft_data.py
uvx --from google-colab-cli python scripts/run_colab_ministral_sft.py --smoke   # base + sft150, 2 steps, 4 queries each
uvx --from google-colab-cli python scripts/run_colab_ministral_sft.py           # base, sft150, sftall (A100)
uvx --from google-colab-cli python scripts/run_colab_ministral_sft.py --gpu L4  # same on an L4, FP8 serving
uv run scripts/evaluate_ministral_sft.py --results benchmarks/results/ministral-effi-sft-l4
```

The controller uses existing Colab compute units, runs everything in one session
(it retries while no A100 is available), downloads each experiment's zip (responses, adapter, training log and
receipts) as soon as it finishes, and stops the session at the end or on any error.
Rerunning skips experiments already downloaded. The local evaluation times original
and rewrite together (paired), so it does not depend on the machine that measured
the stored baselines.

## Run of record

The full run used a Colab **L4** (no A100 was available), QLoRA as above, FP8 serving
for all three experiments. QLoRA training took about 10 min for `sft150` (57 optimizer
steps) and 17 min for `sftall` (93 steps); both ended with training loss near 0.06.
Every response stopped on its own (none reached 8,192 tokens). Adapters are in
`benchmarks/results/ministral-effi-sft-l4/` (gitignored; see the `ministral-sft-models`
skill). Responses, per-query evaluations, training logs and receipts are committed in
`benchmarks/sft/ministral_effi_results/` (`evaluation_summary.json` has the totals).

The validation run reused the two trained adapters (uploaded to the VM and checked by
SHA-256, `adapter_source.json`) with the same FP8 L4 serving. One `val_sft150` response
reached the 8,192-token limit; the other 299 stopped on their own.

Rebuilding the SFT data no longer reproduces the training files exactly: the Effi-SQL
reference timings in `benchmarks/sft/effi_sql_references_duckdb.jsonl` were re-measured
after the files were built, so three queries near the 1/1.1x cutoff change. The committed
training files are the ones the adapters were trained on (their SHA-256 is in each
`training_receipt.json`).

## Results

All numbers come from `scripts/evaluate_ministral_sft.py`: exact result equivalence on
the benchmark fixture, then paired timing (warm-up plus 5 alternating runs, medians),
with a second round for anything above 1.1x. "Faster than 1.1x" means both rounds.
"Every query" is the geometric-mean speedup when every failed, unverified or copied
rewrite counts as 1.0x (the original is kept). One greedy sample per query.

### Validation: 100 golden queries (choosing the adapter)

| | `base` | `sft150` | `sftall` |
| --- | ---: | ---: | ---: |
| Equivalent rewrites | **48** | 18 | 30 |
| Faster than 1.1x | **9** | 3 | 3 |
| Speedup, every query | **1.039x** | 1.023x | 1.035x |
| Speedup, equivalent rewrites | 1.08x | 1.14x | 1.12x |
| Could not be verified (binder errors, out of memory) | **12** | 38 | 26 |
| Unchanged copies | **2** | 15 | 8 |
| Unparseable or truncated SQL | **1** | 5 | 5 |
| Not equivalent | 21 | 20 | 21 |
| Equivalent but slower than 1/1.1x | 6 | 1 | 1 |

On the RL training distribution (SQLStorm/DuckDB golden queries), SFT on Effi-SQL
**hurts correctness**: both adapters produce far fewer equivalent rewrites than `base`,
mostly because more of their SQL fails to bind or runs out of memory, and they copy the
input more often. Their equivalent rewrites are faster on average, but `base` is ahead
overall. **Between the adapters, `sftall` is better** on every correctness row and
overall, so it is the adapter to start RL from; `base` itself scored higher than either.

### Test: 271 OOD queries (JOB, TPC-DS, DSB, TPC-H), reported once

| | `base` | `sft150` | `sftall` |
| --- | ---: | ---: | ---: |
| Equivalent rewrites | 98 | 148 | **154** |
| Not equivalent | 58 | 38 | **34** |
| Could not be verified | 96 | 58 | **53** |
| Faster than 1.1x | **17** | 9 | 8 |
| Speedup, equivalent rewrites | 0.93x | **0.99x** | 0.95x |
| Speedup, every query | 0.975x | **0.994x** | 0.973x |

| Test, by benchmark (equivalent / faster than 1.1x) | `base` | `sft150` | `sftall` |
| --- | ---: | ---: | ---: |
| JOB (113) | 40 / 10 | 82 / 3 | 92 / 4 |
| TPC-DS (99) | 36 / 4 | 40 / 3 | 39 / 2 |
| DSB (37) | 9 / 2 | 11 / 1 | 7 / 1 |
| TPC-H (22) | 13 / 1 | 15 / 2 | 16 / 1 |

On the test benchmarks, which are closer to Effi-SQL in style, SFT **improves
correctness** (most on JOB) but finds fewer confirmed speedups; no model beats the
originals overall.

### Effi-SQL the model did not train on

| | `base` | `sft150` |
| --- | ---: | ---: |
| 150 Effi-SQL not in `sft150`'s training set: equivalent | 90 | 78 |
| faster than 1.1x | 18 | **39** |
| speedup, equivalent rewrites | 1.08x | **1.49x** |
| speedup, every query | 1.05x | **1.23x** |

Within Effi-SQL, SFT more than doubles the confirmed speedups. (`sftall` trained on all
Effi-SQL, so it has no held-out Effi-SQL results; Effi-SQL is not test data in v7.)

**Caveats.** 100 validation queries and one greedy sample per model; counts such as 9
against 3 are small. Serving is FP8 on an L4, so absolute numbers are not directly
comparable with the Bedrock zero-shot run, but all three models here were served and
measured identically. The Bedrock and Qwen zero-shot runs were timed once against stored
baselines, so their speedup counts are not comparable with the paired, two-round counts
above.
