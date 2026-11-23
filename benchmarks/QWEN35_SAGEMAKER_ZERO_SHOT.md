# Qwen3.5-9B zero-shot SageMaker test pass

## Authorized experiment

The user selected Qwen3.5-9B and four of the cheapest compatible SageMaker GPUs.
This is inference only: one zero-shot rewrite per original input, followed by
DuckDB benchmarking and output comparison. There are no model-weight updates,
examples, execution-feedback revisions, or invalid-output repair attempts.

The population is the previously frozen `splits/v1/test.jsonl`: **1,121 cases**,
comprising 550 ID and 571 OOD cases. Seven identical inputs share responses,
giving **1,114 unique model requests**. Training and validation are excluded.
This is a new experiment, separate from the older Qwen3.8-27B MLX pass.

## Reproducibility

- Model: `Qwen/Qwen3.5-9B`, Apache-2.0, ungated.
- Revision: `c202236235762e1c871ad0ccb60c8ee5ba337b9a`.
- Reported safetensors parameters: 9,653,104,368, below the requested 32B ceiling.
- AWS region/account: `us-east-2` / `617847241307`.
- Image: AWS vLLM `server-sagemaker-cuda-v2.8.3`, pinned by digest
  `sha256:329cb656349290257f958e9526af45c3bb28575dd4873af03e4cdb0264182b51`.
- CUDA 13 host: `al2023-ami-sagemaker-inference-gpu-4-1`.
- Precision: BF16; tensor parallelism 1; each replica runs its own model.
- Serving bounds: context 32,768, up to two sequences per replica, chunked
  prefill batch 2,048, eager execution, image/video inputs disabled.
- Prompt: exactly `INSTRUCTION` from `scripts/blind_rewrite_pass.py`, then the
  frozen SQL in `<sql>` tags in one user message. Dataset identifiers, schema,
  statistics, profiles, references and baseline times are not sent to the model.
- Temperature 0, seed 0, at most 8,192 output tokens, thinking disabled.
- Source input, instruction, request, model revision and candidate checksums are
  recorded. Source SQL is not truncated to fit the context.

The complete tokenizer check found a longest prompt of 20,414 content tokens.
An initial 16K-context deployment was stopped before returning any model output;
the corrected launch uses 32K. The tokenizer check is now a launch prerequisite.
Historical deployment/cleanup receipts remain in the local history directory.

The exact model was not found in the current JumpStart catalog. The deployment
uses AWS's documented vLLM SageMaker container, whose tested model list includes
Qwen3.5-9B. This is a custom model deployment, not a claimed JumpStart recipe.
See [AWS's deployment guide](https://aws.github.io/deep-learning-containers/vllm/deployment/sagemaker/)
and [tested models](https://aws.github.io/deep-learning-containers/vllm/models/).

## Compute and lifecycle

The November 23, 2026 public Ohio SageMaker price catalog lists `ml.g6.xlarge`
hosting at **$1.1267/hour per L4 replica**, or **$4.5068/hour for four**.
AWS approved quota request `a496bb41ade44f41a7c16a02fa785472DG3riMsL` to raise
the regional endpoint limit for this type from one to four.

Both initial `ml.g6.xlarge` provisioning attempts failed with AWS
`InsufficientInstanceCapacity`, before producing any model response. Their
endpoints were cleaned up. The next compatible L4 type, `ml.g6.2xlarge`, costs
$1.222/hour per replica ($4.888/hour for four). Quota request
`47ad1365a42445eead89b6d9e1cecc159gQprVau` requests four replicas of this type.
The model, prompt, test membership and candidate count are unchanged by this
infrastructure fallback.

AWS opened a support case for the `ml.g6.2xlarge` increase. While it was pending,
an attempt used **one `ml.g6.12xlarge`, four L4s**,
at **$5.752/hour**. The vLLM server uses data parallelism 4 and tensor parallelism
1, providing four independent model replicas on that host. Endpoint instance
count is one; GPU count is four. This is distinct from four single-GPU endpoint
instances. That attempt also failed with `InsufficientInstanceCapacity` and was
cleaned up without producing a response. On November 23, AWS subsequently
confirmed the `ml.g6.2xlarge` endpoint quota is **four**. The current attempt uses
four of those single-L4 instances, costing **$4.888/hour at full scale**. Its
endpoint is `qwen35-9b-zs-20261123214500`. All previous endpoints were removed
before this launch. A quota increase permits allocation; it does not reserve
physical GPU capacity.

This `ml.g6.2xlarge` attempt also failed with `InsufficientInstanceCapacity`
at 22:16 UTC on November 23, after approximately 31 minutes. No model response
was produced. Endpoint deletion was confirmed at 22:16:37 UTC; the local
receipt preserves AWS's failure reason. Rewriting and benchmarking have not
started, and no replacement endpoint was launched after this failure.

The runner initially loads one replica and retains the first actual test output
as its smoke check. It then scales to four replicas and submits up to eight
concurrent requests. No separate trial candidate for a test query is discarded.
SageMaker response streaming avoids the shorter regular-invocation timeout.
The runner stops after three infrastructure errors rather than silently
continuing through a failed service or regenerating candidates.

A cloud-side EventBridge Scheduler deletion is created **before** provisioning
the endpoint, with a deadline four hours from deployment setup. A normal or
failed local run also deletes its endpoint, model and endpoint configuration.
The scheduled deletion remains if local cleanup fails. Deletion latency and
service behavior mean this is a lifecycle limit, not a guaranteed dollar cap.
The endpoint is removed before local timing begins.

The execution role has scoped image-pull and endpoint-log permissions. A separate
Scheduler role can delete only this experiment's endpoint-name prefix. No stored
access keys are put in the model container or repository.

## Saved outputs

Private S3 prefix:

`s3://sql-rewriting-data-617847241307-use2-20261122/datasets/v1/experiments/qwen35-9b-zero-shot-test-v1/`

This prefix is readable by collaborators with the existing dataset read grant.
Local raw artifacts live in the ignored directory
`benchmarks/results/qwen35-9b-zero-shot-test-v1/`.

The runner saves input/request manifests, a deployment receipt, raw streamed
response events, token usage where returned, generation latency, finish/error
status, per-index SQL files, and the merged rewrite CSV. Invalid or truncated
outputs remain explicit outcomes. Live generation status is in
`qwen35_9b_zero_shot.status.json`; generation completion does not mean equivalence
has been established.

After generation and confirmed endpoint deletion, `benchmark_stored_heldout.py`
reuses compatible local baseline measurements and measures supplemental cases.
One DuckDB worker runs the candidates and records the existing CPU/memory/disk
telemetry and engine diagnostics. The 4x successful-original execution cutoff
remains active. Failed/unavailable baselines do not create invented speedups.
Candidate timings, output-equivalence verdicts and ID/OOD summaries are saved in
the `qwen35_9b_*` CSV/JSON artifacts, then uploaded to the same S3 prefix and pushed.
Equivalence checks on loaded data do not prove equivalence on every database.

## Commands

```sh
uv run scripts/sagemaker_zero_shot.py prepare
uv run scripts/sagemaker_zero_shot.py run --instance ml.g6.2xlarge
uv run scripts/benchmark_stored_heldout.py --wait
# Explicit cleanup if the local generator was interrupted:
uv run scripts/sagemaker_zero_shot.py cleanup
```

The generator refuses to launch into an existing uncleaned deployment. Saved
responses are reused without choosing them by correctness or performance. A new
model, revision, prompt or population requires a separate experiment directory.
