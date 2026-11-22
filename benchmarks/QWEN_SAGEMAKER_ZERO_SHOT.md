# Qwen zero-shot test benchmark through SageMaker

## Current status

SageMaker deployment is blocked by the current AWS account's organization policy.
The AWS identity check succeeded on 2026-11-22 UTC. In `us-east-1`, both
`sagemaker:ListEndpoints` and `sagemaker:ListHubContents` returned
`AccessDeniedException` with an **explicit deny in service control policy
`p-ydr0eutc`**. Reading the policy through `organizations:DescribePolicy` was also
denied. Its complete contents and the scope of other SageMaker actions are unknown.
Refreshing sign-in does not address the explicit policy deny.

No SageMaker resources were created, no inference requests were sent, and no
SageMaker compute charges were incurred by these checks. Model catalog membership,
GPU quota, serving image, instance configuration and pricing remain unverified.
An organization administrator must enable the needed SageMaker operations, or an
account authorized to use SageMaker must be supplied. No organization policy was
changed and no alternate region was used to bypass the restriction.

## Frozen experiment

- Model: the previously selected `Qwen/Qwen3.8-27B`, source revision
  `37561816e66b5b9153b1b64c10968c18c1e6f4a0`, below the user's 32B limit.
  Availability on SageMaker has **not** been established; do not silently
  substitute a different Qwen release or size.
- Population: all 1,121 cases from `splits/v1/test.jsonl` (550 ID, 571 OOD).
  Training and validation cases are excluded.
- One candidate per test query; zero examples, no schema, statistics, execution
  plans, baseline timing, reference solution, tools or execution feedback.
- Exact instruction: `INSTRUCTION` in `scripts/blind_rewrite_pass.py`, followed
  by the query inside `<sql>` tags, in a single user message. The preparation
  receipt records its SHA-256. Query IDs and split labels remain local metadata.
- Temperature 0, at most 8,192 output tokens, thinking disabled. Confirm these
  options against the actual serving API before sending requests.
- Preserve raw responses, generated SQL, token counts when provided, generation
  latency, model/serving revision, request hashes, truncation and error status.
  Invalid or truncated candidates remain outcomes; no feedback-driven repair.
- Keep this SageMaker run separate from the earlier local 4-bit MLX run. Record
  the actual precision/quantization after selecting a supported deployment.

Prepare the logical chat requests locally without creating an endpoint:

```sh
uv run scripts/prepare_sagemaker_zeroshot.py
```

This writes `prompts.jsonl` and `prepare.json` under the ignored directory
`benchmarks/results/qwen-sagemaker-heldout-v1/`. The logical request is not yet
claimed to be a valid InvokeEndpoint payload: that depends on the selected
serving container. The preparation step verifies the frozen test manifest,
unique IDs, split counts and every input SQL hash.

## Execution after access is available

1. Resolve the exact model and a published SageMaker hosting configuration;
   verify the execution role, GPU quota, supported context length and hourly cost.
   If this exact release is absent, assess a custom serving route explicitly.
2. Deploy a temporary endpoint and confirm the chat template and response
   format. Use bounded concurrent inference requests with checkpointing. Retries
   after ambiguous network failures must be recorded because server-side execution
   may have occurred; they must never select candidates by benchmark reward.
3. Save the first completed candidate for each test query. Stop and delete the
   endpoint after generation, including failure cleanup; DuckDB evaluation does
   not require a GPU endpoint to remain running.
4. Run DuckDB locally with one benchmark worker and the original fixtures.
   Preserve CPU time/utilization, wall/execution time, peak memory, disk I/O and
   available DuckDB profiles. Kill a rewritten query exceeding 4 times its
   successful positive baseline execution time, excluding setup and export.
   Retain explicit bounds for cases lacking a usable baseline.
5. Separately compare original and rewritten outputs using the existing exact
   equivalence checker. Record `equivalent`, `different` or `not_verified` with
   a reason. This checks the loaded data; it does not prove equivalence on all
   possible databases.
6. Save original and rewritten SQL, baseline and rewritten milliseconds,
   time saved, percentage change, speedup and equivalence verdict in CSV.
   Report ID and OOD separately and count performance improvements as valid
   only when outputs are equivalent. Commit and push the completed artifacts.

The deployment, invocation adapter and SageMaker-to-benchmark integration have
not run. The preparation script and this document describe the frozen contract
and the verified access blocker, not a completed cloud experiment.
