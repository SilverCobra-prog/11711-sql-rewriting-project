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
