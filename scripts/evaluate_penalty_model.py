"""Frozen iterative validation inference; never performs optimizer updates."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'duckrl')]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--arm', required=True)
    p.add_argument('--prepared', type=Path, default=Path('/validation'))
    p.add_argument('--adapter', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    import torch
    from datasets import Dataset
    from peft import PeftModel
    from transformers import Mistral3ForConditionalGeneration
    from huggingface_hub import snapshot_download
    from trl import GRPOConfig, GRPOTrainer
    from train_iterative_grpo import iterative_tokenizer, prompt_for
    from ministral_sft_common import MODEL, REVISION, DOWNLOAD_IGNORE
    from grpo_timeout_termination import install_timeout_termination
    from duckrl import env
    from duckrl.sql_budget import SQLBudgetedIterativeRewriteEnv
    import colab_grpo as protocol
    install_timeout_termination(GRPOTrainer)
    args.out.mkdir(parents=True, exist_ok=True)
    output = args.out / 'responses.jsonl'
    if output.exists() and output.stat().st_size:
        raise ValueError('Refusing to mix inference attempts; use an explicit new output directory')
    tasks = [json.loads(line) for line in (args.prepared / 'validation_tasks.jsonl').read_text().splitlines()]
    if len(tasks) != 100 or len({t['query_index'] for t in tasks}) != 100:
        raise ValueError('Expected all 100 unique validation originals')
    rank = int(os.environ.get('LOCAL_RANK', '0'))
    torch.cuda.set_device(rank)
    torch.distributed.init_process_group('nccl')
    env.configure(threads=2, memory_limit='12GB', verify_timeout_s=60, sql_wall_budget_s=300,
        orig_timeout_s=60, verify_workers=2, stream_results=True, exact_disk_comparison=True,
        lazy_original_analysis=True, max_cached_databases=2,
        allowed_read_directories=[str(args.prepared)], **protocol.REWARD_SETTINGS)
    # Common environment for all three policies. The evaluation does not select
    # candidates by their training reward or update any model weights.
    env.configure_iterative_reward(1.0)
    for task in tasks:
        env.register_task_dbs(str(task['query_index']), task['database'], task['database'], [])
    tokenizer = iterative_tokenizer()
    records = [dict(prompt=prompt_for(t['sql']), sql=t['sql'], task_id=str(t['query_index']),
                    explain_analyze=t['explain_analyze']) for t in tasks]
    base = snapshot_download(MODEL, revision=REVISION, ignore_patterns=DOWNLOAD_IGNORE)
    model = Mistral3ForConditionalGeneration.from_pretrained(base, dtype=torch.bfloat16,
        device_map={'': rank}, attn_implementation='sdpa')
    model.config.max_position_embeddings = model.config.text_config.max_position_embeddings
    model = PeftModel.from_pretrained(model, str(args.adapter), is_trainable=False)
    model.eval()
    before = hashlib.file_digest((args.adapter / 'adapter_model.safetensors').open('rb'), 'sha256').hexdigest()
    seen = set()
    by_id = {str(t['query_index']): t for t in tasks}

    def capture(environments, **kwargs):
        env.reward_env(environments)
        with output.open('a') as stream:
            for episode in environments:
                index = str(episode.task_id)
                if index in seen or index not in by_id:
                    raise ValueError('Duplicate or unknown validation query generated')
                seen.add(index)
                stream.write(json.dumps(dict(model=args.arm, query_index=int(index),
                    input_sha256=by_id[index]['input_sha256'], submitted_sql=episode.submitted,
                    protocol_outcome=episode.outcome, attempts=len(episode._candidate_sql),
                    sql_wall_used_s=episode._sql_wall_used_s)) + '\n')
                print(f'VALIDATION_RESPONSE {args.arm} {len(seen)}/100 query={index}', flush=True)
        return [0.0] * len(environments)

    class InferenceOnlyTrainer(GRPOTrainer):
        def prediction_step(self, model, inputs, prediction_loss_only, ignore_keys=None):
            # The normal tool loop and reset lifecycle run, but neither a policy
            # loss nor an optimizer step is computed during validation.
            self._prepare_inputs(inputs)
            return torch.zeros((), device=self.accelerator.device), None, None

    cfg = GRPOConfig(output_dir=str(args.out / 'runtime'), seed=0, data_seed=0,
        per_device_train_batch_size=1, gradient_accumulation_steps=4, generation_batch_size=4,
        num_generations=4, num_generations_eval=1, per_device_eval_batch_size=4,
        max_completion_length=8192, max_tool_calling_iterations=7, temperature=0.0,
        top_p=1.0, beta=0.0, bf16=True, gradient_checkpointing=False,
        use_vllm=True, vllm_mode='colocate', vllm_tensor_parallel_size=1,
        vllm_gpu_memory_utilization=0.50, vllm_max_model_length=40960,
        vllm_enable_sleep_mode=True, vllm_importance_sampling_correction=False,
        shuffle_dataset=False, report_to='none', remove_unused_columns=False)
    data = Dataset.from_list(records)
    trainer = InferenceOnlyTrainer(model=model, args=cfg, train_dataset=data.select(range(4)),
        eval_dataset=data, processing_class=tokenizer, reward_funcs=capture,
        environment_factory=SQLBudgetedIterativeRewriteEnv)
    trainer.evaluate()
    if trainer.state.global_step != 0 or len(seen) != 100:
        raise ValueError('Inference coverage incomplete or an optimizer update occurred')
    after = hashlib.file_digest((args.adapter / 'adapter_model.safetensors').open('rb'), 'sha256').hexdigest()
    if before != after:
        raise ValueError('Saved adapter changed during evaluation')
    receipt = dict(model=args.arm, queries=100, optimizer_updates=0, adapter_sha256=before,
        base_model=MODEL, base_revision=REVISION, temperature=0, trajectories_per_query=1,
        max_rewrite_attempts=3, max_tool_calling_iterations=7, max_completion_tokens=8192,
        split='v8 validation', gpu=torch.cuda.get_device_name(rank),
        scope='greedy iterative rewriting with original EXPLAIN ANALYZE; independent paired timings follow locally')
    (args.out / 'generation_receipt.json').write_text(json.dumps(receipt, indent=2))
    print('VALIDATION_GENERATION_COMPLETE ' + args.arm, flush=True)
    torch.distributed.destroy_process_group()


if __name__ == '__main__':
    main()
