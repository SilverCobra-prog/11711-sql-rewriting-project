# Low-cost Qwen 27B RL pilot: proposed approach

This is a plan, not an executed training run. No cloud training resources have
been created and no model weights have been updated. The local one-pass Qwen
generation experiment remains separate from RL.

## Hardware routes

The laptop's observed inference rate does not support a few-hour full 27B online
RL experiment. RL samples multiple candidates and performs gradient updates, so
it is more work than the current single-candidate sweep. Use GPU training with
LoRA adapters and a bounded pilot, then measure actual step times.

- **Colab:** request an A100 or H100 runtime, subject to account entitlement and
  availability. Paid plans do not guarantee a particular GPU. Check the allocated
  GPU and memory with `nvidia-smi` before installing or loading the model.
- **24 GB GPU:** Unsloth documents 4-bit QLoRA and RL support for Qwen3.8-27B
  with tight settings; context length, rollout count and framework overhead still
  determine whether a specific configuration fits. An A100/H100 provides more
  headroom than an L4. A single 16 GB T4 is not the target for this 27B pilot.
- **Free alternative:** Kaggle offers quota-limited GPUs. Unsloth provides a
  free-notebook route for Qwen3.8-27B. Availability, multi-GPU configuration and
  speed must be tested; fitting weights does not establish a few-hour runtime.
- **AWS:** EC2 `p5.4xlarge` has one H100 with 80 GB GPU memory. It is the relevant
  single-GPU size; `p5.48xlarge` has eight H100s and is a different cost scale.
  Verify offering, account GPU quota, capacity and current price before launch.
  No AWS instance has been launched for this plan.

## Proposed bounded training run

1. Use the CUDA-compatible
   `unsloth/Qwen3.8-27B-unsloth-bnb-4bit` checkpoint, not the Apple MLX build.
   Resolve and pin the checkpoint revision and tested runtime versions first.
2. Freeze the base model and vision components. Train language LoRA adapters
   with GRPO, starting with rank 16 and short contexts. Unsloth and TRL support
   this approach; validate memory fit with the first batch.
3. Select 200–500 short, runnable SQL inputs with small, meaningful nonempty
   outputs and cheap original execution. Deduplicate and split by query/template
   family; keep paired Effi-SQL variants together. Do not silently truncate SQL.
4. Start with 2–4 candidates per prompt, a 512–1,024-token completion cap, and
   50–100 optimizer updates as a pilot budget. Keep Qwen thinking disabled for
   direct SQL. Truncated output is not accepted as a complete rewrite.
5. Run 5–10 complete updates first, including rollout generation, SQL reward
   evaluation and backpropagation. Extrapolate from measured seconds per update
   and set a wall-clock/checkpoint budget. A few-hour target is not a guarantee
   of convergence or completion of training across all 6,000 inputs.

## Reward and evaluation work

Use DuckDB, not an LLM judge, to establish output equality. Reject invalid,
unsafe, mismatched or incomplete SQL from positive performance rewards. Candidate
outputs must preserve columns/types, values, duplicates, NULLs and required
ordering. Unverified comparisons are not positive examples.

A proposed reward is -2 for invalid/different/timeout cases and, for confirmed
equal outputs, `clip(log2(original_time / rewritten_time), -1, 1)`. No-change
output has zero speed reward. This formula is a proposed starting point and has
not been used to train the model. Reward stability and gaming need pilot tests.

Prepare each database/fixture once per reward worker and cache original results
where queries/data are deterministic. Keep candidate timing isolated, retain the
4x cutoff, and recheck promising speedups with repeated measurements before
using them as strong training signals. Do not run all 6,000 benchmarks at every
training step; use a held-out subset periodically and the full corpus for final
evaluation. Additional data seeds can expose rewrites that accidentally agree
on one empty or narrow dataset.

If SQL evaluation moves to Colab/AWS, remeasure original SQL on that same CPU,
DuckDB version and data before calculating speed rewards. Laptop milliseconds
are not a valid cloud-CPU timing baseline. Checkpoint adapters frequently to
persistent storage because notebook sessions can end. No dataset upload or
public reward endpoint has been configured.

## Sources checked November 21, 2026

- [Google Colab FAQ: variable resources and premium GPU availability](https://research.google.com/colaboratory/faq.html)
- [Unsloth Qwen3.8 training guide: QLoRA, RL and notebooks](https://unsloth.ai/docs/models/qwen3.8/train)
- [TRL GRPO trainer](https://huggingface.co/docs/trl/grpo_trainer)
- [TRL vLLM integration](https://huggingface.co/docs/trl/vllm_integration)
- [Kaggle notebook hardware and session documentation](https://www.kaggle.com/docs/notebooks)
- [AWS P5 specifications](https://aws.amazon.com/ec2/instance-types/p5/)
