# Requested Qwen3.8-27B comparison

## Request and current status

The user requested timing improvements relative to baseline, output equivalence,
and use of [Qwen/Qwen3.8-27B](https://huggingface.co/Qwen/Qwen3.8-27B).
The exact model exists; its model card documents 27B parameters, below the
user's 32B maximum. The selected source revision is
`37561816e66b5b9153b1b64c10968c18c1e6f4a0`. Its Safetensors metadata reports
27,781,427,952 BF16 parameters, including the model's vision components.

No Qwen inference or benchmark has run. The initial preparation assumes a new
blind rewrite pass, with a question pending to confirm whether the user instead
intended review of existing rewrites. The [status receipt](qwen3_8_27b.status.json)
records the checks and prepared-input hash. The existing Ministral verification
and final-results publisher continue independently.

## Execution route

On November 21, 2026, the `us-east-1` native Bedrock catalog listed Qwen3 models
but not this exact Qwen3.8-27B model. No different Qwen version was substituted.
Hugging Face's model metadata listed live hosted mappings for DeepInfra, Novita,
Cerebras, Featherless, Nscale, OVHcloud and Scaleway. No compatible inference API
credential or cached Hugging Face token was configured in this environment.
Provider availability does not establish access, precision, price or quota for
this account.

An alternative [MLX 4-bit build](https://huggingface.co/mlx-community/Qwen3.8-27B-4bit)
exists at revision `b935172e4bb5dcd0543774a34748fb92422e3027`. This is a quantized
derivative, not the original BF16 weights. BF16 weights alone exceed this laptop's
36 GiB memory; a local run therefore needs quantization and an appropriate
context budget. No weights were downloaded and no new hosted endpoint was
provisioned. The execution route is awaiting the user's preference.

## Planned comparable experiment

The prepared local input manifest has the same 6,369 stable indices and SQL as
the Ministral experiment. DSB remains included, MusicBrainz remains excluded,
and explicitly excluded indices 1683 and 3571 stay excluded. The 300 Effi-SQL
references remain separately labeled independent inputs, never paired answers
in a prompt.

For a new rewrite pass, use the same fixed SQL-only optimization instruction
documented in [BLIND_REWRITE_PASS.md](BLIND_REWRITE_PASS.md), with temperature 0,
an 8,192-token output cap, and Qwen's thinking disabled for direct SQL output.
These are planned comparison controls, not a claim that a request has run.
No schema, data rows, example rewrites, plans, timings or prior errors enter the
prompt. Preserve raw responses, extracted SQL and provenance separately from
Ministral results. Pin the actual provider, model identifier, serving precision
if available, settings and response usage before a full run.

DuckDB measurements, not model estimates, determine runtime. The 4x-original
execution cutoff remains active and SQL benchmark workers do not overlap.
Local model inference must be scheduled so model memory/computation does not
silently contaminate the SQL timing comparison. Output equivalence is determined
by the existing exact-result comparator on the same prepared data, rather than
by an LLM judgment. No mismatch triggers automatic repair or removal.

## Timing report available now

The already-running Ministral experiment can be analyzed without a Qwen call:

```sh
python3 scripts/summarize_rewrite_timings.py
```

`ministral_14b_timing_comparison.csv` retains all query indices and reports:

| Column | Formula / meaning |
| --- | --- |
| `time_saved_ms` | baseline execution ms minus rewritten execution ms |
| `time_reduction_percent` | 100 times time saved divided by baseline execution ms |
| `speedup_baseline_over_rewrite` | baseline execution ms divided by rewritten execution ms |
| `correctness_qualified` | Both executions succeeded, timings are finite/positive, and output status is `equivalent` |

Positive time reduction means faster execution; negative values mean slower.
Failed executions have no successful latency ratio. Raw valid timing pairs are
visible even for unverified/different outputs, but only correctness-qualified
rows contribute to aggregate improvements in the summary JSON. That summary
records faster/slower counts, median and geometric-mean speedup, summed times,
the exact source CSV hash, timestamp and formulas.

While output checks remain pending, the verified subset is incomplete and may
not represent all datasets. These are single-sample observed comparisons, not
repeated paired measurements or proof of a statistically meaningful speedup.
The completion publisher regenerates and pushes this timing report after output
verification finishes. A future Qwen run uses separate paths and model labels.
