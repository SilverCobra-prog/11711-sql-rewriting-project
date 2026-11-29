"""vLLM training options and evidence for NF4/LoRA weight synchronization."""
import hashlib
import json
from pathlib import Path


def rollout_options(enabled):
    if not enabled:
        return {'use_vllm': False}
    return {'use_vllm': True, 'vllm_mode': 'colocate', 'vllm_enable_sleep_mode': True,
        'vllm_gpu_memory_utilization': .4, 'vllm_max_model_length': 4096,
        'vllm_tensor_parallel_size': 1}


def tensor_hash(tensor):
    return hashlib.sha256(tensor.detach().contiguous().view(-1).cpu().view(__import__('torch').uint8).numpy().tobytes()).hexdigest()


def audit_sync(trainer, run):
    """Fail rather than silently train if synchronizing mutates the frozen NF4 base."""
    backend = trainer.vllm_generation
    original = backend.sync_weights
    base = next(p for p in trainer.model.parameters() if type(p).__name__ == 'Params4bit')
    path = Path(run) / 'vllm-sync.jsonl'
    def sync():
        before = tensor_hash(base)
        original()
        after = tensor_hash(base)
        policy = hashlib.sha256()
        for name, p in trainer.model.named_parameters():
            if 'lora_' in name:
                policy.update(name.encode())
                policy.update(tensor_hash(p).encode())
        sampler = backend.llm.llm_engine.model_executor.driver_worker.model_runner.model
        sample = hashlib.sha256()
        for name, p in sampler.named_parameters():
            sample.update(name.encode())
            sample.update(tensor_hash(p.detach().reshape(-1)[:1024]).encode())
        evidence = {'step': trainer.state.global_step, 'frozen_base_unchanged': before == after,
            'policy_sha256': policy.hexdigest(), 'sampler_sample_sha256': sample.hexdigest()}
        with path.open('a') as output:
            output.write(json.dumps(evidence) + '\n')
        if before != after:
            raise RuntimeError('vLLM synchronization mutated frozen NF4 base weights')
    backend.sync_weights = sync


def validate_probe(run):
    rows = [json.loads(l) for l in (Path(run) / 'vllm-sync.jsonl').read_text().splitlines()]
    evidence = {'sync_calls': len(rows), 'steps': sorted({r['step'] for r in rows}),
        'base_unchanged': all(r['frozen_base_unchanged'] for r in rows),
        'policy_changed': len({r['policy_sha256'] for r in rows}) > 1,
        'sampler_sample_changed': len({r['sampler_sample_sha256'] for r in rows}) > 1}
    evidence['passed'] = evidence['base_unchanged'] and evidence['policy_changed'] and \
        evidence['sampler_sample_changed'] and len(evidence['steps']) >= 2
    (Path(run) / 'vllm-probe.json').write_text(json.dumps(evidence, indent=2) + '\n')
    if not evidence['passed']:
        raise RuntimeError('vLLM NF4/LoRA synchronization not demonstrated; see vllm-probe.json')
    return evidence
