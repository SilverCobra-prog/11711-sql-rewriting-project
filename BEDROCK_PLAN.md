# Running the SQL-Rewriting RL Project with Amazon Bedrock + SageMaker

## TL;DR

**Bedrock cannot run your GRPO training.** Bedrock is an inference/serving service. Its managed customization (including reinforcement fine-tuning) works on a limited set of Bedrock-hosted models with a Lambda reward function, and does not let you train LoRA adapters on Qwen3-14B / Mistral NeMo 12B with a multi-turn DuckDB tool loop. (Check the current Bedrock customization docs before relying on this; the list of supported models changes.)

The workable split is:

| Stage | Service | Why |
|---|---|---|
| GRPO + LoRA training (both approaches) | **SageMaker Training Job** | Custom container, your own TRL/verl loop, DuckDB reward in-process |
| Serving the trained models | **Bedrock Custom Model Import** (or a SageMaker endpoint) | Managed, pay-per-use inference; no GPU idling |
| Baselines (R-Bot, LLM-R2 need an LLM) and optional LLM-judge / teacher | **Bedrock Converse API** (Claude, Nova, Llama, etc.) | No infra; one API for many models |
| Final evaluation harness | Any CPU (Fargate / EC2 / local) running DuckDB | DuckDB is embedded; no GPU needed |

## 1. Architecture

```
                 ┌────────────────────────── SageMaker Training Job (GPU) ─────────────────────────┐
 S3: train/val   │  vLLM rollouts ──► N candidates/query ──► DuckDB sandbox (CPU cores, same box)  │
 queries+DB  ───►│        ▲                                   │ run, compare results, read profile │
                 │        │                                   ▼                                    │
                 │   GRPO update (LoRA) ◄── reward (correct? latency, mem, IO, CPU) ◄──────────────│
                 └──────────────┬──────────────────────────────────────────────────────────────────┘
                                │ LoRA adapters + checkpoints
                                ▼
                       S3 (merge LoRA into base → safetensors)
                                │
                  ┌─────────────┴──────────────┐
                  ▼                            ▼
       Bedrock Custom Model Import      (alt) SageMaker endpoint
                  │
                  ▼
   Eval harness (CPU): model rewrite → DuckDB → speedup / memory / IO / CPU
   Baselines: LearnedRewrite, LLM-R2, R-Bot (Bedrock Converse for the LLM parts)
```

Key design choice: **run DuckDB inside the training container.** DuckDB is embedded, so rewards are computed on the training instance's CPU cores. There is no Lambda or separate service, so there is no network latency, and the reward is deterministic with no extra cost.

## 2. Training on SageMaker

### 2.1 Setup
- Region with GPU quota (p5/p4d quotas default to 0 for new accounts; request a quota increase early, it can take days).
- IAM execution role with S3 read/write on your bucket and CloudWatch Logs. Add `aws:SourceAccount` conditions on the trust policy.
- S3 layout:
  ```
  s3://<bucket>/sqlrw/data/{train,val,test}.jsonl   # 80/10/10 split
  s3://<bucket>/sqlrw/dbs/                           # DuckDB database files (musicbrainz etc.)
  s3://<bucket>/sqlrw/output/<run-name>/             # adapters, logs
  ```
- Use `scripts/prepare_benchmark_data.py` (already in this repo) to produce the split and make sure the split is **by query template/database**, not purely random, so the test set is not leaked through near-duplicate queries.

### 2.2 Container
Build a custom Docker image (push to ECR) or use a SageMaker PyTorch DLC and `pip install` at start-up:
- `torch`, `transformers`, `peft`, `trl` (GRPOTrainer) or `verl`, `vllm`, `duckdb`, `sqlglot`, `bitsandbytes`
- Optional: `flash-attn`

### 2.3 Approach 1: fixed profile in prompt
Per training step, per query:
1. Precompute once (cache to S3): `EXPLAIN ANALYZE` / DuckDB profiling JSON for the original query → compress to a compact text form (operator tree, per-operator timing, cardinalities). **Cache this; do not recompute every step.**
2. Prompt = original query + schema + profile text.
3. Sample `G` candidates (GRPO group size, e.g. 8).
4. Reward each candidate (section 2.5).
5. GRPO update on LoRA params.

This is a standard single-turn GRPO setup; `trl.GRPOTrainer` with a custom `reward_funcs` works directly.

### 2.4 Approach 2: tool calls with a fixed budget
Multi-turn rollouts: the model may emit up to `K` tool calls (e.g. `K = 3–5`) before a final answer.
- Tools (executed locally in the container against a read-only DuckDB connection with a timeout and memory limit):
  - `profile(sql)` returns the profiling summary for a candidate
  - `explain(sql)` returns the plan
  - `run_limited(sql)` returns the result hash and wall time
- Use a simple text protocol the model can learn, e.g. `<tool>{"name":"profile","sql":"..."}</tool>` → `<result>...</result>`. **Do not depend on Bedrock/Converse native tool-use for the trained models**; you control the loop in your own code.
- Mask tool-result tokens out of the loss (only train on model-generated tokens).
- Cap total context length; truncate profiles.
- Frameworks: `verl` or `trl` with a custom rollout function. Multi-turn is substantially harder than approach 1; build approach 1 first.
- Reward the final answer. Optionally add a small penalty per tool call so the model learns to be economical. This is how it "learns which tool calls to make".

### 2.5 Reward function
```python
def reward(orig_sql, cand_sql, con):
    # 1. Parse/validity gate
    if not parses(cand_sql): return -1.0
    # 2. Correctness gate: result equality (order-insensitive unless ORDER BY), via hash of sorted rows
    if not same_result(con, orig_sql, cand_sql, timeout=T): return -1.0
    # 3. Efficiency: median of 3-5 runs after 1 warm-up, same thread count, same cache state
    r_lat = clip(log(t_orig / t_cand), -1, 2)
    r_mem = clip(log(mem_orig / mem_cand), -1, 1)   # peak memory from DuckDB profiler
    r_io  = clip(log(io_orig / io_cand), -1, 1)     # bytes scanned/read
    r_cpu = clip(log(cpu_orig / cpu_cand), -1, 1)
    return 0.6*r_lat + 0.15*r_mem + 0.15*r_io + 0.10*r_cpu
```
Notes:
- Correctness is a hard gate (negative reward); efficiency terms are secondary, matching your stated design.
- Cache `t_orig` and the original result hash per query (compute once before training).
- Latency is noisy. Use medians, pin threads, run candidates sequentially per worker, and use a timeout (e.g. 2× original) so slow candidates do not stall training.
- Guard against reward hacking: reject candidates with `LIMIT`/`WHERE false` additions that change results (the equality check handles this), and compare on a larger sample DB than the one used in prompts if possible.
- Parallelize: DuckDB reward workers on the instance's CPU cores (`multiprocessing`) while GPUs generate.

### 2.6 Launching the job
Use the SageMaker Python SDK (`ModelTrainer` in v3, or `Estimator` in v2) with your image and an entry script:

```python
# sketch; adjust to the SDK version you have installed
from sagemaker.pytorch import PyTorch
est = PyTorch(
    entry_point="train_grpo.py", source_dir="train/",
    role=ROLE, instance_type="ml.g6e.12xlarge", instance_count=1,   # see 2.7
    framework_version="2.5", py_version="py311",
    hyperparameters={"model": "Qwen/Qwen3-14B", "approach": 1, "group_size": 8, "lora_r": 32},
    use_spot_instances=True, max_wait=..., max_run=...,
    checkpoint_s3_uri="s3://<bucket>/sqlrw/output/<run>/ckpt",
)
est.fit({"train": "s3://.../data", "dbs": "s3://.../dbs"})
```
- **Enable managed spot + S3 checkpointing** to cut cost up to ~70%; GRPO loops must resume from checkpoint cleanly.
- Log rewards, correctness rate, and speedup to CloudWatch or SageMaker Managed MLflow.

### 2.7 Instance choice and **budget reality check**
Your proposal says ≈24 GPU-hours on H100 for under \$50 total. On SageMaker this is probably **not achievable with H100s**:

| Instance | GPUs | Approx. on-demand \$/hr (verify current pricing) | Fit |
|---|---|---|---|
| ml.p5.48xlarge | 8× H100 | tens of \$/hr (>\$50/hr) | A single hour exceeds the budget; you cannot rent 1 H100 |
| ml.p4d.24xlarge | 8× A100 40GB | ~\$30–40/hr | Too expensive for 24 h |
| ml.g6e.xlarge/2xlarge | 1× L40S 48GB | ~\$2–4/hr | **LoRA/QLoRA on 12–14B fits**; 24 h ≈ \$50–100 |
| ml.g5.12xlarge | 4× A10G 24GB | ~\$7/hr | QLoRA only, tight |

Recommendations:
1. Use **QLoRA (4-bit) on a single L40S (g6e)** for each model, with spot, and budget ~\$50–100 per model rather than \$50 total. Or shrink: fewer steps, smaller group size, subsample queries.
2. If you must have H100s, use a different provider (Lambda, RunPod, etc.) for training and still use AWS for serving/eval. The SPA paper's \$12.95 for 24h implies ~\$0.54/GPU-hr, which is not an AWS price.
3. Ask for AWS credits (e.g. academic programs) and update the compute section of the proposal. The proposal currently states "H100 GPUs from Amazon SageMaker", so this should be reconciled.
4. Rollout generation dominates; vLLM colocated with the trainer (as in verl/TRL's vLLM mode) is important for throughput.
5. First run a tiny smoke test (50 queries, 20 steps) on a g6e to validate the reward pipeline before spending real money.

## 3. Serving through Bedrock

### 3.1 Custom Model Import
1. Merge LoRA into the base: `PeftModel.from_pretrained(base, adapter).merge_and_unload()` and save as Hugging Face **safetensors** with tokenizer and config (Bedrock imports full weights; do not expect to import separate adapters; verify in the current docs).
2. Upload to `s3://<bucket>/sqlrw/merged/<model>/`.
3. Create an import job: console → Bedrock → *Imported models*, or
   ```bash
   aws bedrock create-model-import-job \
     --job-name qwen3-14b-sqlrw-v1 \
     --imported-model-name qwen3-14b-sqlrw-v1 \
     --role-arn <role-with-s3-read> \
     --model-data-source '{"s3DataSource":{"s3Uri":"s3://<bucket>/sqlrw/merged/qwen3-14b/"}}'
   ```
4. Invoke with `bedrock-runtime` `InvokeModel` using the **imported model ARN** (body format follows the model's native/HF format; set `max_gen_len`/`max_tokens` explicitly).
5. Cost: billed per 5-minute window the model copy is active (cold-start after idle); **delete the imported model when done**.
6. Confirm both architectures are in the currently supported list (Qwen family and Mistral are supported at the time of writing, but check; NeMo 12B has a large vocab and long context, so confirm context limits).

Alternative: deploy the merged model to a **SageMaker real-time endpoint** (vLLM/LMI container) if Custom Model Import does not accept a model or you need tighter control. Cost is hourly, so tear it down after evaluation.

### 3.2 Tool loop at inference time (approach 2)
Keep the tool loop in your own Python code: call `InvokeModel` → parse `<tool>` → run DuckDB locally → append `<result>` → call again, up to `K` turns. Do not rely on Converse `toolConfig` for the imported models.

## 4. Baselines and judges via Bedrock Converse

- **R-Bot, LLM-R2**: they need a general-purpose LLM. Use a Bedrock model through the Converse API (e.g. a Claude Sonnet/Haiku model or Llama). Pick one model and fix it for all baseline runs for reproducibility; record the model ID and date.
- **LearnedRewrite**: no LLM needed; runs on CPU.
- Optional: use a stronger Bedrock model as a **zero-shot reference** ("frontier LLM with the same profile") to contextualize your RL gains.

```python
import boto3
from botocore.config import Config
br = boto3.client("bedrock-runtime", region_name="us-east-1",
                  config=Config(retries={"max_attempts": 5, "mode": "adaptive"}))
resp = br.converse(
    modelId="us.anthropic.claude-sonnet-4-6",   # verify with `aws bedrock list-foundation-models`
    messages=[{"role": "user", "content": [{"text": prompt}]}],
    inferenceConfig={"maxTokens": 1024, "temperature": 0.0},
)
text = resp["output"]["message"]["content"][0]["text"]
```
- **Always set `maxTokens`** explicitly (an unset value reserves far more quota and causes `ThrottlingException`).
- Use cross-region inference profile IDs (`us.` prefix) for throughput.
- Retry only on throttling/timeouts/5xx; never on `ValidationException`/`AccessDeniedException`.
- Request model access and quota increases before starting baseline runs.

## 5. Evaluation

Run on CPU (Fargate task, EC2 `c7i`, or locally) against the held-out 10% test split:
- For each method (LearnedRewrite, LLM-R2, R-Bot, Approach 1 for each model, Approach 2 for each model): rewrite → DuckDB → record correctness, latency, peak memory, bytes read, CPU time.
- Use identical hardware, thread count, DuckDB version, and warm/cold-cache protocol for all methods. Report median of repeated runs.
- Report: % correct, geometric-mean speedup (over correct rewrites only and over all with failures counted as 1×), P90/tail regressions, and number of tool calls (approach 2).
- Use the 10% validation split for checkpoint selection and the test split only once.

## 6. Cost control

- Tag all resources (`project=sqlrw`) and set an AWS Budget alert (e.g. \$40 and \$50).
- Spot training with S3 checkpoints.
- Delete imported Bedrock models and SageMaker endpoints right after eval.
- Cache original-query latency/profile/result hashes once.
- Pilot on small data first.

## 7. Suggested order of work

1. Request GPU quota (g6e and/or p5) and Bedrock model access (baseline LLM + Custom Model Import availability in your region).
2. Finish the data split and cache original latency, result hash, and profile per query (`scripts/prepare_benchmark_data.py`).
3. Implement and unit-test the DuckDB reward function locally on CPU.
4. Reproduce baselines (LearnedRewrite, LLM-R2, R-Bot via Bedrock Converse) on the validation split.
5. Smoke-test approach 1 GRPO locally or on a g6e for ~20 steps.
6. Full approach 1 runs (Qwen3-14B, Mistral NeMo 12B).
7. Implement approach 2 multi-turn rollouts; smoke test, then train.
8. Merge LoRA → Bedrock Custom Model Import → run test-set evaluation.
9. Tear down everything; write up.

## 8. Open questions to confirm in AWS docs/console

- Exact list of architectures and size limits for Bedrock Custom Model Import in your region (Qwen3-14B, Mistral NeMo 12B).
- Whether Bedrock's managed reinforcement fine-tuning supports any open-weight model you could use (it likely does not cover your exact models or the tool loop).
- Current SageMaker pricing and quotas for g6e/p4d/p5.
- Whether your course/lab has AWS credits.
