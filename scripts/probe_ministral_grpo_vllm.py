"""Measure Ministral base rollouts and audit live vLLM adapter synchronization."""
import json
from pathlib import Path
import time


def main():
    import torch
    from accelerate import Accelerator
    from huggingface_hub import snapshot_download
    from peft import LoraConfig, get_peft_model
    from transformers import Mistral3ForConditionalGeneration
    from trl.generation.vllm_generation import VLLMGeneration
    from ministral_sft_common import MODEL, REVISION, DOWNLOAD_IGNORE
    from train_iterative_grpo import iterative_tokenizer, prompt_for
    from grpo_golden import load_tasks
    accelerator = Accelerator()
    base = snapshot_download(MODEL, revision=REVISION, ignore_patterns=DOWNLOAD_IGNORE)
    model = Mistral3ForConditionalGeneration.from_pretrained(base, dtype=torch.bfloat16,
        device_map={'': accelerator.local_process_index}, attn_implementation='sdpa')
    torch.manual_seed(0)
    model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=0.0,
        target_modules=r'.*language_model.*\.(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)$',
        task_type='CAUSAL_LM', bias='none'))
    model.eval()
    tok = iterative_tokenizer()
    tasks = [r for r in load_tasks() if r['schema'] == 'tpch'][:2]
    messages = [prompt_for(r['sql']) for r in tasks]
    prompts = [tok.apply_chat_template(m, tokenize=True, add_generation_prompt=True,
        return_dict=False) for m in messages]
    encoded = tok.pad({'input_ids': prompts}, return_tensors='pt').to('cuda')
    cap = 128
    def hf_run():
        with torch.inference_mode():
            return model.generate(**encoded, do_sample=False, max_new_tokens=cap,
                                  min_new_tokens=cap, use_cache=True)
    hf_run(); torch.cuda.synchronize()
    started = time.perf_counter(); hf_ids = hf_run(); torch.cuda.synchronize()
    hf_seconds = time.perf_counter() - started
    del hf_ids, encoded
    torch.cuda.empty_cache()
    engine = VLLMGeneration(model=model, accelerator=accelerator, processing_class=tok,
        mode='colocate', tensor_parallel_size=1, gpu_memory_utilization=0.50,
        max_model_length=40960, max_num_seqs=2, enable_sleep_mode=True,
        max_completion_length=cap, temperature=0.0, generation_kwargs={'min_tokens': cap})
    expected_q = []
    original_iterator = engine._iter_named_params
    def audited_params():
        for name, tensor in original_iterator():
            if name.endswith('layers.0.self_attn.q_proj.weight'):
                expected_q[:] = [tensor.detach().clone()]
            yield name, tensor
    engine._iter_named_params = audited_params
    engine.generate(prompts, images=None, num_generations=1)
    torch.cuda.synchronize(); started = time.perf_counter()
    result = engine.generate(prompts, images=None, num_generations=1)
    torch.cuda.synchronize(); vllm_seconds = time.perf_counter() - started
    engine.sync_weights()
    source = next(m for n, m in model.named_modules()
                  if n.endswith('layers.0.self_attn.q_proj') and hasattr(m, 'lora_B'))
    loaded_model = engine.llm.llm_engine.model_executor.driver_worker.model_runner.model
    loaded_name, loaded_weight = next((n, p) for n, p in loaded_model.named_parameters()
                                     if n.endswith('layers.0.self_attn.qkv_proj.weight'))
    def audit():
        if not expected_q:
            raise AssertionError('No merged Q projection was streamed to vLLM')
        expected = expected_q[0]
        actual = loaded_weight[:expected.shape[0]]
        if not torch.equal(expected, actual):
            raise AssertionError(f'Live vLLM Q projection differs from merged RL policy: {loaded_name}')
        return actual.detach().clone()
    original = audit()
    with torch.no_grad():
        saved = source.lora_B['default'].weight.detach().clone()
        source.lora_B['default'].weight.add_(0.01)
    engine.sync_weights()
    changed = audit()
    if torch.equal(original, changed):
        raise AssertionError('Adapter change did not reach live vLLM weights')
    with torch.no_grad():
        source.lora_B['default'].weight.copy_(saved)
    engine.sync_weights()
    audit()
    receipt = {'model': MODEL, 'revision': REVISION, 'gpu': torch.cuda.get_device_name(),
        'prompts': len(prompts), 'completion_tokens_per_prompt': cap,
        'transformers_seconds': hf_seconds, 'vllm_seconds_including_sync': vllm_seconds,
        'generation_speedup': hf_seconds / vllm_seconds,
        'live_adapter_sync': 'verified before and after adapter mutation',
        'vllm_completion_lengths': [len(x) for x in result[1]],
        'scope': 'generation microbenchmark; not full GRPO update throughput'}
    out = Path('/artifacts/ministral_vllm_probe.json')
    out.write_text(json.dumps(receipt, indent=2) + '\n')
    print('VLLM_PROBE_PASSED ' + json.dumps(receipt), flush=True)


if __name__ == '__main__':
    main()
