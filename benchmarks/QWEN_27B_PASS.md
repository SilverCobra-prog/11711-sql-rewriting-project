# Requested Qwen3.8-27B comparison

## Request and current status

The user requested timing improvements relative to baseline, output equivalence,
and use of [Qwen/Qwen3.8-27B](https://huggingface.co/Qwen/Qwen3.8-27B).
The exact model exists; its model card documents 27B parameters, below the
user's 32B maximum. The selected source revision is
`37561816e66b5b9153b1b64c10968c18c1e6f4a0`. Its Safetensors metadata reports
27,781,427,952 BF16 parameters, including the model's vision components.

The user confirmed **new SQL rewrites and benchmarking**, using the **local
4-bit MLX build**. The pinned weights have been downloaded. A real smoke test
generated a valid rewrite for query 1 in 71.365 seconds, with 610 input tokens,
457 output tokens, about 7.61 output tokens/second, and 18.639 GB reported peak
model memory. Parsing passed; this is not an execution or equivalence verdict.
The full 6,235-request generation pass is running and reuses that first response.
Qwen SQL benchmarking has not started. The [status receipt](qwen3_8_27b.status.json)
and local generation progress identify the current phase. The existing Ministral
verification and final-results publisher continue independently.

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
context budget. The user selected this quantized build. Its downloaded
Safetensors files total 16,054,541,349 bytes. No new hosted endpoint was provisioned,
and model generation does not make Bedrock or hosted inference calls.

## Comparable experiment

The prepared local input manifest has the same 6,369 stable indices and SQL as
the Ministral experiment. DSB remains included, MusicBrainz remains excluded,
and explicitly excluded indices 1683 and 3571 stay excluded. The 300 Effi-SQL
references remain separately labeled independent inputs, never paired answers
in a prompt.

The new rewrite pass uses the same fixed SQL-only optimization instruction
documented in [BLIND_REWRITE_PASS.md](BLIND_REWRITE_PASS.md), with temperature 0,
an 8,192-token output cap, and Qwen's thinking disabled for direct SQL output.
The local smoke test and full pass use these controls.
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

## Local pipeline and reproducibility

The local runtime is pinned to Python 3.13, `mlx-vlm==0.6.8`,
`opencv-python==4.12.0.88`, and `numpy==2.2.6`. The compatible binary-wheel pins
avoid an unnecessary OpenCV source build. MLX/runtime versions, generator source
hash, request-file hash, model revision and decoding controls are saved in
`results/qwen3_8-27b-pass1/generation.json`. Loading uses `trust_remote_code=False`
and prompt prefill uses 512-token chunks to limit intermediate memory. Inputs are
never silently truncated. Over-context inputs, incomplete responses, parse
failures and runtime failures get explicit records.

Each distinct input gets one candidate. The same SQL validator used for Ministral
rejects writes, incomplete responses, EXPLAIN hiding a write, and changes to the
number/types of result-producing statements. Raw text, token counts, finish
reason, generation latency, token throughput and peak model memory are retained.
There is no model repair loop or execution feedback. Per-index SQL files are
saved before the next request; exact duplicates share a model response while
retaining separate benchmark indices.

The user clarified that the **first round is zero-shot**, while **benchmarking
and equivalence checking remain enabled**. All 6,235 prepared requests were
checked against the fixed instruction plus the input SQL: one user message,
no demonstration pairs, previous candidates, timings, errors or database context.
The initial generation does not retry an invalid candidate. Benchmark timeout
retries, when applicable, execute the saved SQL and do not ask the model for a
new rewrite. The 300 Effi-SQL reference entries are independent inputs, not
examples supplied alongside their originals.

Generation runs in a child process which exits and releases model memory before
SQL benchmarking starts. The orchestrator also waits for the previous Ministral
output-comparison worker to finish. GPU generation may overlap the earlier
correctness checks, but it does not overlap Qwen's measured benchmark phase.
The stages are:

1. Generate and persist all Qwen candidates locally.
2. Unload the model, wait for the earlier SQL queue, then benchmark candidates
   with the existing profiling and 4x-original execution cutoff.
3. Annotate the Qwen CSV with exact output-comparison statuses on the same data.
4. Calculate time saved, percent reduction and speedup, limiting improvement
   aggregates to successful output-equivalent pairs.
5. Commit and push only Qwen result artifacts, checking the branch, remote and
   unrelated staged changes before publication.

Commands from the repository root:

```sh
# The first real smoke response is retained for the full pass.
uv run --python 3.13 scripts/qwen_local_rewrite_pass.py generate --limit 1

# Run or resume the full experiment and final result push.
python3 scripts/run_qwen_experiment.py
```

The generator command without `--limit` resumes generation alone. Completed
response files are reused; changed model/runtime/request/source settings are
rejected on resume. A process lock prevents duplicate orchestrators. No candidate
is selected using benchmark or correctness feedback.

| Path under `benchmarks/` | Purpose |
| --- | --- |
| `results/qwen3_8-27b-pass1/` | Manifests, responses, metadata and per-index `sql/` files |
| `results/models/Qwen3.8-27B-4bit/` | Pinned local weights; Git-ignored |
| `qwen3_8_27b.csv` | Timing/resource results, later annotated with equivalence status |
| `qwen3_8_27b_equivalence.csv` | Compact output verdicts and reasons |
| `qwen3_8_27b_timing_comparison.csv` | Time differences, ratios and correctness qualification |
| `qwen3_8_27b.status.json` | Current phase and model-selection receipt |

[OUTPUT_EQUIVALENCE.md](OUTPUT_EQUIVALENCE.md) defines Qwen's output labels as
well. Matching test output is not proof for all possible databases. Timings are
single-sample observations subject to cache state, profiling overhead and system
noise. No mismatch causes SQL repair or removal.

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
