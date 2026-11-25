# Qwen3.5-9B test-only zero-shot pass on Colab

[Open the notebook in Colab](https://colab.research.google.com/github/SilverCobra-prog/11711-sql-rewriting-project/blob/main/notebooks/qwen35_9b_zero_shot_colab.ipynb).

Select **Runtime > Change runtime type > GPU**, then run the cells in order.
If the repository link is unavailable to your Google account, upload the local
`notebooks/qwen35_9b_zero_shot_colab.ipynb` using Colab's **Upload notebook**
button. The notebook embeds a checksum-verified ZIP containing the seven required
Python modules, frozen test/task manifests and selected test source files. It
does not clone GitHub, request GitHub access, include training/validation query
manifests or include databases or credentials. Rebuild that embedded snapshot
after changing the runner with `python3 scripts/build_colab_notebook.py`.
Google sign-in, GPU allocation and permission to mount your Google Drive must
be completed in your own Colab session. Preparing this notebook does not start
a Google GPU, buy compute units or subscribe to a paid plan. Free GPU availability,
hardware and session lifetime are variable; completion in one session is not
guaranteed. See the [Colab FAQ](https://research.google.com/colaboratory/faq.html).
Your laptop does not perform generation, but a disconnected browser does not
guarantee that a free Colab runtime continues. Use the saved checkpoints to resume.

## Experiment

Only the frozen `benchmarks/splits/v1/test.jsonl` is selected: **1,121 cases,
550 ID and 571 OOD**, comprising 1,114 unique prompts. Train and validation
are excluded. The existing source and manifest checksums are verified before
loading the model. MusicBrainz and previously excluded long queries stay excluded.

The model is `Qwen/Qwen3.5-9B` at revision
`c202236235762e1c871ad0ccb60c8ee5ba337b9a`, using the text-only
`Qwen3_5ForCausalLM` loader described in the
[Transformers documentation](https://huggingface.co/docs/transformers/en/model_doc/qwen3_5).
To target a 16 GB Colab GPU, weights use bitsandbytes **NF4 with double
quantization and FP16 compute**. This is a separate experiment from the attempted
SageMaker BF16 run; quantization and software/hardware versions are recorded.
GPU execution, especially the longest prompts, still needs validation on an
allocated runtime. No CUDA GPU is available on the development laptop for that
validation. Optional DeltaNet kernels may affect performance; no throughput
or completion-time claim is made for this unmeasured runtime.

The prompt comes unchanged from `blind_rewrite_pass.INSTRUCTION`, followed by
the SQL in `<sql>` tags. There are no examples, schemas, plans, timings, result
feedback, repair loops or training. Greedy decoding disables thinking, allows
8,192 output tokens and enforces a 32,768-token context budget without truncating
SQL. Each unique prompt gets at most one attempted response. The first notebook
generation cell retains one actual test candidate; the following cell resumes
the same directory and skips it. Exact duplicate prompts share that candidate.

## Checkpoints and outputs

Results go to `MyDrive/sql-rewriting/qwen35-9b-colab-nf4-test-v1/`.
Each attempt writes an intent checkpoint before generation, then saves the raw
text, token counts, elapsed generation time, finish status, GPU/software metadata,
validated candidate SQL and its checksum. The exported `sql/NNNNNN.sql` files
and `rewrites.jsonl` retain per-query indices and ID/OOD membership. Invalid,
truncated, interrupted and failed outputs remain outcomes; they are not repaired
or regenerated. A GPU runtime error stops the loop so the error can be inspected.
An interrupted intent with no saved output is explicitly incomplete, not a
successful rewrite. Version changes on resume are rejected rather than mixed.

After a disconnect, reopen the notebook, mount the same Drive folder and rerun.
The runtime must use the package versions in `software.json`; the setup cell
reads those versions if the file exists. Model weights live in the disposable
runtime cache; no model weights, database files or credentials are zipped.
Use the final export cell to download the outputs ZIP, including partial results
if desired. Do not put AWS or GitHub credentials into this notebook.

## Local benchmarking and equivalence

Unzip the downloaded archive into a separate folder on your laptop. The ZIP
contains the contents of the run directory directly. Importing rebuilds execution
paths for this machine and checks prompt/model/candidate provenance:

```sh
uv run --with duckdb==1.4.3 --with boto3 --with 'botocore[crt]' --with tokenizers python scripts/colab_zero_shot.py import --source /path/to/unzipped-outputs
uv run scripts/benchmark_stored_heldout.py --colab --no-push --work-dir benchmarks/results/qwen35-9b-colab-nf4-test-v1
```

The second command requires every unique attempt checkpoint to be imported.
It runs on this laptop with the original database files, carries forward compatible
same-machine baseline measurements, measures supplemental original cases, and
uses the existing single DuckDB worker, 4x successful-baseline execution cutoff,
profiling and CPU/memory/disk telemetry. It then runs the existing loaded-data
output-equivalence checks. Generation time is separate from SQL execution time.
Failed or unavailable originals do not receive invented speedups.

Results use the separate `benchmarks/qwen35_9b_colab_nf4_*` CSV/JSON prefix.
The Colab path makes no AWS calls or S3 uploads and does not automatically push
results. Publication can happen after import/evaluation from the existing laptop
checkout. No AWS compute is launched for this route. The failed SageMaker endpoint
was deleted before this notebook was prepared.

## CLI-operated A100 continuation (November 25)

The official `google-colab-cli` 0.8.0 was authenticated using its OAuth2 flow
as the user's CMU account. No `gcloud` installation or browser automation is
required after this one-time authorization. The existing account compute-unit
balance is used; no plan or additional units were purchased.

`qwen35-test-a100` was allocated and `nvidia-smi` confirmed an
**NVIDIA A100-SXM4-40GB**. The same NF4/FP16 protocol is retained. The earlier
T4 worker was interrupted and its ZIP checkpoint validated locally before the
T4 runtime was released: **23 generated candidates and one interrupted attempt**
were preserved. That interrupted candidate is not regenerated. Candidate
generation subsequently succeeded on the A100. Hardware is stored per response,
so T4 and A100 generation timings remain distinguishable.

The A100 initially had Transformers 5.22.1 and Accelerate 1.15.0. The resume
guard rejected this before generating a candidate. They were changed to the
recorded versions, **Transformers 5.24.1 and Accelerate 1.16.0**, alongside
PyTorch 2.14.1+cu130, bitsandbytes 0.50.2 and DuckDB 1.4.3. The optional
`causal_conv1d` and `flash-linear-attention` kernels are absent, so Transformers
reports slower reference implementations. A100 throughput must be measured;
an initial 3–6-hour estimate assumed a 3–6x improvement over the first T4 sample
and is not a measured completion forecast.

The notebook source bundle and prior checkpoints were transferred through the
CLI. Generation runs from a kernel using a subprocess whose output is streamed
back through Python, because inherited subprocess stdout was not reliably
visible in the CLI. The remote work directory is
`/content/qwen35-9b-colab-nf4-test-v1`, separate from the original Drive mount.

`scripts/monitor_colab_a100.py` periodically retrieves an atomic-file checkpoint
snapshot through the CLI's file API, validates the ZIP, and stores the latest
ZIP locally under ignored `benchmarks/results/colab-cli-a100/`. It also uploads
that ZIP to a private, app-created Google Drive file using the existing
`drive.file` OAuth grant. Drive upload failures remain explicit in
`benchmarks/qwen35_9b_colab_a100.status.json`; the local copy is retained.
The per-run SSH key and authentication/session material are not committed.

Google rejected the Drive API calls with HTTP 403 `accessNotConfigured` because
no Google Cloud quota project was set. No project or billing configuration was
created. The active monitor uses `--skip-drive` and retains local backups.

The monitor releases the A100 after generation, repeated transfer failures,
a stopped worker or a 24-hour monitor limit. On successful completion and
GPU release, it imports outputs to this laptop and launches the existing local
benchmark/equivalence pipeline. This controller still runs on the laptop:
keep it awake and connected for periodic backup and automatic GPU cleanup.
If the controller is unavailable, Colab's own runtime limits still apply, but
automatic cleanup by this script cannot be guaranteed.

```sh
uvx --from google-colab-cli colab --auth oauth2 sessions
uvx --from google-colab-cli colab --auth oauth2 status -s qwen35-test-a100
# Already-running job: inspect and checkpoint; does not create a new runtime.
uvx --from google-colab-cli python scripts/monitor_colab_a100.py --skip-drive
```

Do not start a second monitor for the same session. Saved SQL is never selected
or regenerated based on timing or equivalence outcomes.

## Fast-kernel and vLLM continuation

The exact unchanged user-message prompt is in [ZERO_SHOT_PROMPT.md](ZERO_SHOT_PROMPT.md).
The continuation uses [colab_vllm_zero_shot.py](../scripts/colab_vllm_zero_shot.py)
in `/content/qwen-vllm-env`, an isolated environment on the same A100 allocation.
Installed versions were vLLM **0.34.0**, `vllm-bnb-plugin` **0.0.3**, PyTorch
**2.14.0**, Transformers **5.22.2**, bitsandbytes **0.50.2**,
`flash-linear-attention`/`fla-core` **0.6.0**, `causal-conv1d` **1.7.0**, and
DuckDB **1.4.3**. CUDA 13.0 was available under `/usr/local/cuda`.

The CUDA convolution extension was compiled from its official source package
with two build jobs, then a small CUDA convolution was executed successfully.
The normal multi-architecture build completed; the proposed A100-only rebuild
was not needed and no third-party kernel implementation was modified. The
vLLM logs independently confirmed **FlashAttention 2** and **Triton/FLA GDN
prefill**. vLLM chooses its native optimized implementations; installation of
an external package alone is not treated as evidence that every one of its
functions is used internally.

The old generator continued while dependencies installed. A Linux
[boundary helper](../scripts/stop_colab_at_boundary.py) watched atomic progress
updates, stopped the process, and checked there was no active A100 attempt
before terminating it. If a boundary were missed, the same attempt would be
resumed. The observed transition preserved **161 attempts: 157 generated,
3 invalid, and the one earlier interrupted T4 attempt**. No additional query
was interrupted by this switch. The receipt is `vllm-transition.json`.

The vLLM loader retains in-flight NF4 double quantization and FP16 compute,
with the pinned original model/tokenizer revision. The loader implementation
is checked for NF4 and double-quantization settings before requests are admitted.
Engine settings are:

| Setting | Value |
|---|---|
| Concurrent requests / maximum sequences | 4 |
| Scheduling | Pending inputs sorted by full prompt token count |
| Admission | Fill a freed slot immediately; admit each request key once |
| Model context | 32,768 tokens; no SQL truncation |
| Chunked prefill budget | 4,096 tokens |
| Generation | One candidate, greedy temperature 0, seed 0, maximum 8,192 output tokens |
| Mode | Text only; no tools, schema, examples, query results or runtime feedback |
| Memory allocation target | 90% of the A100 |
| CUDA graphs | Enabled; full and piecewise captures verified in logs |

Each finished response is saved immediately with its raw text, token usage,
finish reason, SQL/candidate checksum, request latency and session metadata.
Existing generated, invalid and interrupted outcomes are skipped rather than
regenerated. The tokenizer preflight explicitly requests `return_dict=False`
and verifies a flat integer token list: the initial vLLM startup caught a
`BatchEncoding` adapter error before any actual request was admitted. That
startup failure did not produce or discard a SQL candidate. The corrected
adapter was tested against the actual installed tokenizer before resuming.

The worker began producing new responses at approximately **20:26 UTC on
November 25**. Its first 410 completed requests took about 323 seconds and
produced approximately 157 output tokens/second. These were shorter prompts,
so query count alone is not a valid forecast for the remaining longer cases.
A planning estimate used the remaining SQL token lengths, the weighted ratio
of output tokens to SQL input tokens in completed responses, and measured
vLLM output throughput, respecting the 8,192-token output cap per request.
That snapshot estimated approximately 285,000 remaining output tokens and
30 minutes of decoding; **30–60 minutes** was communicated as a planning
range allowing longer prompts and other overhead, not a confidence interval
or guarantee. SQL benchmarking/equivalence time is separate.

The raw benchmark and equivalence CSVs preserve `generation_engine`,
`generation_runtime_variant`, `generation_gpu`, `generation_concurrency`,
`generation_software` and the available generation-runner checksum. Engine
changes can affect numerical details and greedy output, so the run does not
claim byte-identical inference across Transformers and vLLM. The same frozen
test set and one-candidate policy apply to both; output equality is measured
later against the original SQL on the loaded databases.

The monitor now makes bulk ZIP snapshots with a temporary CPU-only control
kernel **on the same VM**, then downloads the ZIP through the official file
API. It never executes snapshot code in the model's busy kernel. The temporary
kernel is shut down afterward; no additional VM/GPU is allocated. A completion
marker is included only if it existed before the snapshot began, avoiding a
mixed snapshot being mistaken for a finished run. ZIP integrity, the test
population and candidate checksums are verified locally. Startup logs are
included. Four live admission records are reported as in progress, separately
from interrupted outcomes. A local lock prevents two monitors running together.

After generation and GPU release, the monitor runs local evaluation and then
commits/pushes only the Colab result artifacts, unless `--no-push` is supplied.
It refuses publication if the branch/remote changes or unrelated files are
staged. No model weights, credentials, runtime keys or database files are added
to Git. Local backups remain active because the Google Drive API quota-project
requirement has not been configured.
