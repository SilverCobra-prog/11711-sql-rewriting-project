# Qwen3.5-9B three-shot A100 benchmark

This experiment changes the prompt of the previous zero-shot run by adding
three fixed training demonstrations. It does not train model weights.
Experiment identifier: `qwen35-9b-colab-nf4-three-shot-test-v1`.

## Training demonstrations

The frozen examples are in [few_shot/v1/examples.json](few_shot/v1/examples.json).
They were selected exclusively from the 4,400-query training split using the
existing Ministral-14B rewrite results and their saved loaded-data equivalence
checks. Selection considered compactness and whether the rewrite preserves
the SQL without assuming unprovided uniqueness constraints. No validation or
test outcome was used to choose demonstrations.

| Query index | Training source | Transformation | Historical speedup |
| --- | --- | --- | --- |
| 1592 | SQLStorm / JOB | Project and filter the title input before joining | 2.68x |
| 5289 | SQLStorm / TPC-H | Filter lineitems before joining and aggregating | 2.34x |
| 274 | DuckDB | Count inequality-join pairs without the derived ID projection | 1.36x |

These are historical measurements, not newly repeated timing experiments.
Equality was verified on the loaded data and is not a universal proof. In
particular, example 1592's saved check returned zero rows in both versions;
the SQL was also inspected for preservation of predicates and multiplicity.
The examples explain possible optimization mechanisms without promising
that a CTE is faster: DuckDB can already apply the same transformations.
All original evidence, row counts, SQL hashes, source model, and training
manifest checksum are retained in the JSON.

The loader checks the frozen examples checksum, source SQL hashes, training
membership when the full training manifest is present, and disjointness from
the test set by query index, SQL hash, and leakage-family hash. The runtime
bundle contains only the selected three training demonstrations and frozen
test inputs, rather than the entire training corpus.

## Prompt and generation

[FEW_SHOT_PROMPT.md](FEW_SHOT_PROMPT.md) contains the exact prompt template.
Each example supplies original SQL, optimized SQL, and a short explanation.
The same ordered examples are used for every test query; there is no retrieval
or example tuning per test case. The instruction claiming that no examples
are available is replaced explicitly.

The frozen cohort remains **1,121 test cases** (550 ID and 571 OOD), corresponding
to **1,114 unique prompts**. No validation or remaining training query is
rewritten. Duplicate prompts share one model response. Each unique prompt
gets one attempted response, including invalid, truncated, or interrupted
outcomes; there is no automatic repair or regeneration.

Generation retains the previous vLLM serving configuration:

- `Qwen/Qwen3.5-9B`, revision `c202236235762e1c871ad0ccb60c8ee5ba337b9a`.
- One Colab A100, bitsandbytes NF4 double quantization, FP16 computation.
- Thinking disabled, greedy decoding, seed 0, at most 8,192 output tokens.
- Four concurrent requests, sorted by full prompt length, continuous batching.
- 32,768-token context, chunked prefill, 4,096 batched prefill tokens.
- Full SQL is retained; overlong prompts fail preflight instead of truncating.

Local preflight found a maximum **21,076 content tokens**; adding a 128-token
chat-template allowance and the full output budget fits the context. The
runtime separately checks exact tokenized chat prompts before admission.

The pinned core packages match the prior vLLM run: vLLM 0.34.0, plugin 0.0.3,
PyTorch 2.14.0, Transformers 5.22.2, bitsandbytes 0.50.2, FLA/fla-core 0.6.0,
causal-conv1d 1.7.0, and DuckDB 1.4.3. The causal convolution extension is
built only for A100 `sm_80` to avoid compiling unused GPU architectures.
Only its build flags change; CUDA kernels remain unchanged and are checked
against a PyTorch convolution reference. The source archive and patched
build-script hashes are saved in the remote setup receipt.
The checkpoint monitor includes that receipt as `kernel-build.json` in the
downloaded archives.

## Collection, benchmarking, and equivalence

The official Colab CLI uses the existing authenticated CMU account and compute
units. No new subscription or credits are purchased. No AWS service, Drive
upload, or computer-use automation is needed.

The controller limits setup to 30 minutes and generation monitoring to four
hours. It checks for startup failure and has a final GPU-stop fallback. Once
generation starts, the monitor downloads bulk checkpoints about once per
minute. It creates a separate temporary CPU kernel on the same VM to archive
files; this does not allocate another GPU VM. It validates archive integrity,
the frozen population, request keys, and generated SQL checksums.
It retries transient HTTP 503 allocation failures up to three times, only when
no VM reached `READY`; it never uses this retry policy for model requests.

The first two allocation attempts returned Colab HTTP 503 `Service Unavailable`
before any runtime or model request started. Their operator logs were retained
separately and allocation was retried with the same prompts and A100 type.

On completion, the GPU is released **before** local SQL evaluation. The existing
single DuckDB benchmark worker records execution time, CPU usage/utilization,
process and DuckDB memory, and OS and DuckDB disk I/O. It retains the four-times
successful-baseline runtime cutoff, 300-second first slice, and up to a
3,600-second deferred retry where applicable. Setup and full case deadlines
remain separate from measured query execution.

Exact loaded-data comparison checks result-set counts, columns/types, duplicate
multiplicity, NULLs, and ordering under the existing comparator. Non-equivalent
outputs, execution failures, and unverifiable outputs remain visible in the CSV.
Nothing from execution or equivalence is sent back to the model.

Artifacts use `benchmarks/qwen35_9b_colab_three_shot*`:

- `_rewrites.csv`: stored SQL, statuses, timings, telemetry, prompt/model provenance.
- `_equivalence.csv` and `_timing_comparison.csv`, with summary JSON files.
- `_vs_zero_shot.csv`: all 1,121 cases paired with zero-shot, including failures.
- `_vs_zero_shot.summary.json`: coverage, outcome counts, and paired timing summaries.

Paired speedups are calculated only when **both** rewrites passed loaded-data
equivalence and execution; a ratio above one favors three-shot. The full-case
denominator and failure counts remain in the report. Separate single-pass
timings do not establish statistical significance.

Raw responses, per-query SQL, tokenizer validation, package versions, source
bundle hash, and checkpoints stay under ignored `benchmarks/results/`. The
public CSVs retain complete generated SQL and provenance. Zero-shot files are
preserved independently. The monitor commits and pushes completed three-shot
result artifacts, and refuses to stage unrelated changes.

## Running and monitoring

With the existing Colab OAuth authorization:

```bash
uvx --from google-colab-cli python scripts/run_colab_few_shot.py
```

This is a new paid-compute invocation using existing units. It creates the
source bundle, provisions an A100, installs the pinned backend, runs generation,
starts checkpoint monitoring, imports results locally, evaluates, and publishes.
Do not launch another copy while the experiment is active.

Operator logs are in `benchmarks/results/colab-cli-a100-few-shot/`:
`controller.log` and `runtime.log`. The public progress file is
`benchmarks/qwen35_9b_colab_three_shot.status.json` after monitoring begins.
The controller and subsequent benchmark run on the laptop, which must remain
awake and connected for checkpointing and automatic cleanup to operate.

Sources: [Colab controller](../scripts/run_colab_few_shot.py),
[runtime setup](../scripts/colab_few_shot_bootstrap.py),
[few-shot protocol](../scripts/colab_few_shot.py),
[shared vLLM runner](../scripts/colab_vllm_zero_shot.py),
[checkpoint monitor](../scripts/monitor_colab_a100.py), and
[paired comparison](../scripts/compare_colab_shots.py).
