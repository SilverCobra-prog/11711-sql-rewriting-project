# vLLM synchronization repair and timing probe

The previous A100 probe failed before an optimizer update. TRL sent text-only
Qwen3.5 parameter names (`model.layers...`) to vLLM's multimodal model, whose
language model lives under `language_model.model...`. Stock TRL 1.18.2 also merges
LoRA into the quantized actor before streaming parameter data, which is unsafe
to treat as an ordinary full-precision reload of an NF4 base.

The repair in `scripts/grpo_vllm.py` takes a different transfer path:

1. Keep the released NF4 base checkpoint loaded once in vLLM.
2. Replace TRL's level-2 sleep (discard weights) with level-1 sleep (offload and
   retain weights), allowing the trainer to use GPU memory between generations.
3. Export only live LoRA tensors, without merging or unmerging the actor.
4. Map text-only PEFT names to the released Hugging Face layout. vLLM's native
   mapper handles internal names and fused projections.
5. Load a versioned adapter using vLLM's LoRA API; attach that adapter explicitly
   to every generation call. Reset prefix caches when the adapter changes.
6. Reuse the installed adapter if waking from sleep with unchanged policy weights.

This is limited deliberately to one colocated GPU/process and plain LoRA with
one default adapter. Unsupported configurations fail explicitly. It retains the
model, reward, three candidates per prompt, optimizer, NF4 base, completion limit
and the newly requested original-query EXPLAIN ANALYZE input. BF16 compute is
explicit for the rollout engine to match the actor. CPU memory must accommodate
the offloaded inference base. No separate inference endpoint is created.

## Evidence collected by the two-update probe

- Full checksums of every packed actor base weight and its nested quantization
  state before/after transfer, and across optimizer updates. Hashing all base
  weights is expensive and enabled only for the compatibility probe.
- Hashes of the live actor adapter and the actual registered worker adapter's
  tensors; both must change across updates.
- Current adapter ID on every generation call; at least two versions must be used.
- Generation token counts and wall time, synchronization wall time, training logs,
  and the ordinary SQL correctness/performance reward outcomes.

`vllm-probe.json` fails unless the base is preserved, both policies change, and
multiple synchronized adapter versions generate responses. This is required GPU
integration evidence; passing mocked CPU tests alone does not establish support.

`rollout_benchmark.json` compares Transformers and vLLM using the same final
adapter, identical tokenized training prompts, twelve sequences (four prompts
repeated three times), and exactly 128 new tokens per sequence. Both have warm-up
calls. Greedy fixed-length decoding isolates generation throughput from different
sample lengths. It excludes adapter transfer, rewards, SQL execution, and
optimizer updates, so its speedup is not an end-to-end training speedup.

The probe also preserves the full original EXPLAIN ANALYZE output and freezes
actual training messages. Only analysis text is trimmed to fit the existing
4,096-token rollout budget; the SQL and 1,024-token completion budget are intact.

## Status at implementation

28 local tests passed, including a mocked two-version synchronization that
forbids stock full-weight synchronization and checks base-mutation detection.
The first eight training originals were profiled on the baseline Mac for prompt
size preflight. One required a tighter bound on analysis text.

A fresh two-update A100 probe was requested through the existing Colab CLI
controller. Its operator directory is
`benchmarks/results/colab-cli-a100-grpo-lora-sync-v1/` (ignored by git). Hardware
assignment, GPU compatibility, and measured speedup are **pending** until the
probe receipts exist. No measured acceleration is claimed here.

## Sources

- [Pinned TRL synchronization code](https://github.com/huggingface/trl/blob/v1.18.2/trl/generation/vllm_generation.py)
- [Pinned Qwen3.5 model and mappings](https://github.com/vllm-project/vllm/blob/v0.34.0/vllm/models/qwen3_5/nvidia/model.py)
- [vLLM LoRA API](https://docs.vllm.ai/en/latest/features/lora/)
- [Pinned LoRA request implementation](https://github.com/vllm-project/vllm/blob/v0.34.0/vllm/lora/request.py)
