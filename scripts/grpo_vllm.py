"""Colocated NF4 GRPO rollouts with LoRA-only synchronization (TRL 1.18.2).

Never merge LoRA into Params4bit. Keep vLLM's initial base weights across sleep
and load versioned adapters through its LoRA API, attaching the current adapter
to every generation request. This implementation supports one GPU/process only.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import time


def engine_overrides():
    """Explicit, auditable memory tuning; unset preserves the existing engine."""
    raw=os.environ.get('GRPO_VLLM_ENGINE_OVERRIDES')
    if not raw:return {}
    value=json.loads(raw)
    allowed={'gpu_memory_utilization','max_num_seqs','max_num_batched_tokens','enforce_eager',
             'language_model_only','limit_mm_per_prompt','enable_chunked_prefill','mm_processor_cache_gb'}
    if set(value)-allowed:raise ValueError('Unsupported rollout override')
    if not .3<=float(value.get('gpu_memory_utilization',.4))<=.65:raise ValueError('Unsafe colocated memory fraction')
    for key in ['max_num_seqs','max_num_batched_tokens']:
        if key in value and (not isinstance(value[key],int) or value[key]<1):raise ValueError('Invalid engine batch bound')
    return value


def rollout_options(enabled, context_limit=4096):
    if not enabled:
        return {'use_vllm': False}
    return {'use_vllm': True, 'vllm_mode': 'colocate', 'vllm_enable_sleep_mode': True,
        'vllm_gpu_memory_utilization': engine_overrides().get('gpu_memory_utilization',.4), 'vllm_max_model_length': context_limit,
        'vllm_tensor_parallel_size': 1}


def tensor_hash(tensor):
    import torch
    return hashlib.sha256(tensor.detach().contiguous().view(torch.uint8).cpu().numpy().tobytes()).hexdigest()


def text_adapter_name(name):
    """PEFT text-only actor -> released Qwen3.5 multimodal HF naming.

    vLLM's HF mapper subsequently maps model.language_model to language_model.model.
    Do not emit internal/fused vLLM names: its LoRA loader handles those itself.
    """
    prefix = 'base_model.model.'
    if not name.startswith(prefix):
        raise ValueError('Unexpected PEFT adapter prefix: ' + name)
    tail = name[len(prefix):]
    if tail.startswith('model.language_model.') or tail.startswith('lm_head.'):
        return name
    if tail.startswith('model.'):
        return prefix + 'model.language_model.' + tail[len('model.'):]
    raise ValueError('Unexpected text-only adapter target: ' + name)


def adapter_hash(state):
    h = hashlib.sha256()
    for name, value in sorted(state.items()):
        h.update(name.encode()); h.update(str(tuple(value.shape)).encode())
        h.update(str(value.dtype).encode()); h.update(tensor_hash(value).encode())
    return h.hexdigest()


def quantized_base_hash(model):
    """Hash all packed base weights AND their nested quantization state."""
    h = hashlib.sha256(); count = 0
    def include(value):
        if hasattr(value, 'detach'):
            h.update(tensor_hash(value).encode())
        elif isinstance(value, dict):
            for key, item in sorted(value.items()):
                h.update(str(key).encode()); include(item)
        elif isinstance(value, (list, tuple)):
            for item in value: include(item)
        else:
            h.update(str(value).encode())
    for name, p in model.named_parameters():
        if type(p).__name__ != 'Params4bit':
            continue
        count += 1; h.update(name.encode()); include(p.data)
        if p.quant_state is None:
            raise RuntimeError('4-bit base parameter has no quantization state')
        include(p.quant_state.as_dict(packed=False))
    if not count:
        raise RuntimeError('Expected a quantized NF4 actor')
    return h.hexdigest()


def loaded_adapter_hash(llm, adapter_id):
    """Inspect actual registered worker adapter tensors, not just the exported file."""
    runner = llm.llm_engine.model_executor.driver_worker.model_runner
    loaded = runner.lora_manager._adapter_manager.get_adapter(adapter_id)
    if loaded is None or not loaded.loras:
        raise RuntimeError('vLLM did not register the current adapter')
    tensors = {}
    def add(name, value):
        if value is None:
            return
        if isinstance(value, (tuple, list)):
            for i, item in enumerate(value): add(f'{name}.{i}', item)
        else:
            tensors[name] = value
    for name, weights in sorted(loaded.loras.items()):
        add(name + '.A', weights.lora_a); add(name + '.B', weights.lora_b)
    if not tensors:
        raise RuntimeError('Loaded vLLM adapter contains no tensors')
    return adapter_hash(tensors), len(tensors)


def install_adapter_sync(run, audit_base=False):
    """Install a narrow runtime shim before GRPOTrainer constructs its vLLM backend.

    Pinned TRL passes no lora_request and always sleeps at level 2, so both paths
    must be adapted together. Stock full-weight merge/sync is never called.
    """
    from trl.generation import vllm_generation as module
    if getattr(module.VLLMGeneration, '_grpo_lora_sync_installed', False):
        raise RuntimeError('Adapter sync shim already installed in this process')
    original_init = module.VLLMGeneration._init_vllm

    def initialize(backend):
        import torch
        from peft import get_peft_model_state_dict
        from safetensors.torch import save_file
        from vllm.lora.request import LoRARequest
        if backend.mode != 'colocate' or backend.tensor_parallel_size != 1 or backend.accelerator.num_processes != 1:
            raise ValueError('NF4 adapter synchronization requires one colocated GPU/process')
        active = backend.model.active_adapters
        if active != ['default']:
            raise ValueError('Expected exactly the default LoRA adapter')
        config = backend.model.peft_config['default']
        if config.use_dora or config.bias != 'none' or config.modules_to_save:
            raise ValueError('Only plain LoRA with frozen base parameters is supported')
        original_llm = module.LLM
        request = None
        version = 0
        last_hash = None
        expected_base = None
        path = Path(run) / 'rollout-adapters'; path.mkdir(parents=True, exist_ok=True)

        def create_llm(**kwargs):
            kwargs.update(engine_overrides())
            kwargs.update(enable_lora=True, max_loras=1, max_cpu_loras=1,
                          max_lora_rank=config.r, lora_dtype='bfloat16', dtype='bfloat16',
                          load_format='bitsandbytes')
            llm = original_llm(**kwargs)
            sleep = llm.sleep
            generate = llm.generate
            def retained_sleep(level=1, **options):
                # Level 2 discards NF4 weights; level 1 offloads and preserves them.
                return sleep(level=1 if level == 2 else level, **options)
            def adapted_generate(*args, **options):
                if request is None:
                    raise RuntimeError('Generation attempted before adapter synchronization')
                if 'lora_request' in options:
                    raise RuntimeError('Unexpected external rollout adapter')
                start = time.monotonic()
                result = generate(*args, lora_request=request, **options)
                with (Path(run) / 'rollout_generation.jsonl').open('a') as output:
                    output.write(json.dumps({'adapter_id': request.lora_int_id,
                        'seconds': time.monotonic() - start,
                        'outputs': sum(len(r.outputs) for r in result),
                        'completion_tokens': sum(len(o.token_ids) for r in result for o in r.outputs)}) + '\n')
                return result
            llm.sleep = retained_sleep
            llm.generate = adapted_generate
            return llm

        module.LLM = create_llm
        try:
            original_init(backend)
        finally:
            module.LLM = original_llm

        def sync():
            nonlocal request, version, last_hash, expected_base
            started = time.monotonic()
            before = quantized_base_hash(backend.model) if audit_base else None
            if audit_base and expected_base is not None and before != expected_base:
                raise RuntimeError('Frozen quantized base changed between optimizer updates')
            # No merge_adapter()/unmerge_adapter() call; no packed uint8 weight transfer.
            state = get_peft_model_state_dict(backend.model, adapter_name='default', save_embedding_layers=False)
            if not state or any('.lora_A.' not in k and '.lora_B.' not in k for k in state):
                raise RuntimeError('Unexpected non-LoRA parameters in rollout adapter')
            state_hash = adapter_hash(state)
            llm = backend.llm
            if backend.enable_sleep_mode:
                torch.cuda.empty_cache()
                llm.wake_up(tags=['weights'])
                backend._llm_weights_sleeping = False
            changed = last_hash != state_hash
            if changed:
                version += 1
                folder = path / f'{version:06d}'; folder.mkdir(exist_ok=False)
                mapped = {text_adapter_name(k): v.detach().cpu().contiguous() for k, v in state.items()}
                save_file(mapped, str(folder / 'adapter_model.safetensors'))
                settings = config.to_dict()
                settings.update(inference_mode=True)
                # JSON serialization mirrors PEFT save_pretrained (sets -> lists).
                (folder / 'adapter_config.json').write_text(json.dumps(settings, default=lambda v: sorted(v) if isinstance(v, set) else str(v)))
                current = LoRARequest(f'grpo-{version}', version, str(folder))
                if not llm.llm_engine.add_lora(current):
                    raise RuntimeError('vLLM refused the current LoRA adapter')
                # Installation is synchronous and generations are drained before sync.
                request = current
                llm.reset_prefix_cache()
                last_hash = state_hash
                for old in path.iterdir():
                    if old.is_dir() and int(old.name) < version - 1:
                        shutil.rmtree(old)
            loaded_hash, tensor_count = loaded_adapter_hash(llm, request.lora_int_id)
            after = quantized_base_hash(backend.model) if audit_base else None
            if audit_base and before != after:
                raise RuntimeError('Adapter synchronization mutated frozen NF4 weights/state')
            expected_base = after
            backend._grpo_sync_evidence = {'policy_sha256': state_hash,
                'sampler_sample_sha256': loaded_hash, 'loaded_adapter_tensors': tensor_count,
                'adapter_id': request.lora_int_id, 'adapter_reloaded': changed,
                'frozen_base_unchanged': before == after if audit_base else None,
                'sync_seconds': time.monotonic() - started, 'transfer': 'lora_only'}
        backend.sync_weights = sync
    module.VLLMGeneration._init_vllm = initialize
    module.VLLMGeneration._grpo_lora_sync_installed = True


def audit_sync(trainer, run):
    """Record each synchronization; full base hashing is enabled only for the probe."""
    backend = trainer.vllm_generation
    original = backend.sync_weights
    def sync():
        original()
        evidence = {'step': trainer.state.global_step, **backend._grpo_sync_evidence}
        with (Path(run) / 'vllm-sync.jsonl').open('a') as output:
            output.write(json.dumps(evidence) + '\n')
    backend.sync_weights = sync


def validate_probe(run):
    rows = [json.loads(line) for line in (Path(run) / 'vllm-sync.jsonl').read_text().splitlines()]
    generations = [json.loads(line) for line in (Path(run) / 'rollout_generation.jsonl').read_text().splitlines()]
    ids = {r['adapter_id'] for r in rows}
    evidence = {'sync_calls': len(rows), 'steps': sorted({r['step'] for r in rows}),
        'base_unchanged': bool(rows) and all(r['frozen_base_unchanged'] is True for r in rows),
        'policy_changed': len({r['policy_sha256'] for r in rows}) > 1,
        'sampler_sample_changed': len({r['sampler_sample_sha256'] for r in rows}) > 1,
        'generations': len(generations), 'generated_adapter_ids': sorted({r['adapter_id'] for r in generations}),
        'all_generations_used_synced_adapter': all(r['adapter_id'] in ids for r in generations),
        'generation_seconds': sum(r['seconds'] for r in generations),
        'sync_seconds': sum(r['sync_seconds'] for r in rows)}
    evidence['passed'] = (evidence['base_unchanged'] and evidence['policy_changed'] and
        evidence['sampler_sample_changed'] and len(evidence['steps']) >= 2 and
        len(evidence['generated_adapter_ids']) >= 2 and evidence['all_generations_used_synced_adapter'])
    (Path(run) / 'vllm-probe.json').write_text(json.dumps(evidence, indent=2) + '\n')
    if not evidence['passed']:
        raise RuntimeError('vLLM NF4/LoRA synchronization not demonstrated; see vllm-probe.json')
    return evidence


def benchmark_rollouts(trainer, tokenizer, dataset, run, tokens=128):
    """Fixed-length, same-policy generation microbenchmark, not SQL evaluation.

    Twelve sequences (4 prompts x 3), identical tokenized inputs, greedy decoding,
    same token count. Transformers runs one sequence at a time to fit the L4;
    vLLM uses its configured bounded scheduler. This isolates throughput from different samples,
    rewards and optimizer work. No model weights are updated here.
    """
    import torch
    from vllm import SamplingParams
    backend = trainer.vllm_generation
    prompts = [row['prompt'] for row in list(dataset)[:4] for _ in range(3)]
    encoded = [tokenizer.apply_chat_template(p, tokenize=True, add_generation_prompt=True,
                enable_thinking=False, return_dict=False) for p in prompts]
    if any(len(ids) + tokens > int(backend.max_model_length or 4096) for ids in encoded):
        raise ValueError('Rollout timing probe exceeds the configured context budget')
    training = trainer.model.training
    trainer.model.eval()
    try:
        # Stock generation sees the live LoRA adapter; vLLM remains asleep/offloaded.
        def hf_generate(ids, count):
            batch = tokenizer.pad({'input_ids': ids}, padding=True, return_tensors='pt').to(trainer.accelerator.device)
            with torch.inference_mode():
                return trainer.model.generate(**batch, do_sample=False, min_new_tokens=count,
                    max_new_tokens=count, use_cache=True, pad_token_id=tokenizer.pad_token_id)
        hf_generate(encoded[:1], 16)
        torch.cuda.synchronize(); started = time.monotonic()
        hf_count = 0
        for ids in encoded:
            result = hf_generate([ids], tokens)
            hf_count += result.shape[0] * (result.shape[1] - len(ids))
            del result
        torch.cuda.synchronize(); hf_seconds = time.monotonic() - started
        torch.cuda.empty_cache()
        # Export the same final adapter and wake the inference engine.
        backend.sync_weights()
        backend.llm.wake_up(tags=['kv_cache'])
        sampling = SamplingParams(n=1, temperature=0, max_tokens=tokens, min_tokens=tokens,
                                  ignore_eos=True, seed=0)
        backend.llm.generate([{'prompt_token_ids': encoded[0]}], sampling_params=SamplingParams(
            n=1, temperature=0, max_tokens=16, min_tokens=16, ignore_eos=True, seed=0), use_tqdm=False)
        torch.cuda.synchronize(); started = time.monotonic()
        outputs = backend.llm.generate([{'prompt_token_ids': ids} for ids in encoded],
                                       sampling_params=sampling, use_tqdm=False)
        torch.cuda.synchronize(); vllm_seconds = time.monotonic() - started
        vllm_count = sum(len(o.token_ids) for r in outputs for o in r.outputs)
        if hf_count != len(encoded) * tokens or vllm_count != hf_count:
            raise RuntimeError('Rollout benchmark output token counts differ')
        evidence = {'sequences': len(encoded), 'new_tokens_per_sequence': tokens,
            'hf_microbatch_size': 1, 'vllm_engine_overrides': engine_overrides(),
            'completion_tokens_each_backend': hf_count, 'hf_seconds': hf_seconds,
            'vllm_seconds': vllm_seconds, 'generation_speedup': hf_seconds / vllm_seconds,
            'scope': 'fixed-length greedy generation only; excludes sync, rewards and optimizer updates',
            'input_policy': 'original EXPLAIN ANALYZE, training prompts only'}
        (Path(run) / 'rollout_benchmark.json').write_text(json.dumps(evidence, indent=2) + '\n')
        return evidence
    finally:
        backend.llm.sleep(level=1)
        backend._llm_weights_sleeping = True
        trainer.model.train(training)
