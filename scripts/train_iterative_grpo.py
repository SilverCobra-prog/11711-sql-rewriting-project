"""Multi-turn GRPO training worker: up to three rewrites, reward on final SQL only."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'duckrl'))

from grpo_common import (BASE, assert_no_held_out_overlap,
    checksum, digest, held_out_signatures, read_jsonl)

PROMPTS_PER_UPDATE = 4  # 16 rollout trajectories / four trajectories per prompt
CHECKPOINT_EVERY_PROMPTS = 200
MAX_REWRITE_ATTEMPTS = 3
MAX_TOOL_CALLING_ITERATIONS = 7  # 3 x (profile + result check), then submit
MAX_COMPLETION_LENGTH = 8192
MAX_PROMPT_LENGTH = 32768
V7_SPLIT = BASE / 'splits/v7'
from ministral_sft_common import MODEL, REVISION


SYSTEM_PROMPT = """You are a DuckDB SQL performance engineer. Rewrite the original query in
up to three sequential attempts. The original query's EXPLAIN ANALYZE is provided as
fixed context. Use profile_query(sql) and check_results(sql) on each candidate before
refining it. Each new candidate should build on the preceding candidate and use the
feedback you received. Preserve duplicates, NULL behavior, output columns and types,
and ordering where specified. A dev result match is not proof of equivalence. Submit
the best inspected candidate after at most three rewrites; if no safe improvement is
found, submit the original SQL. Only the final submission is scored."""


def prompt_for(sql: str):
    user = ("Original SQL:\n<sql>\n" + sql + "\n</sql>\n\n"
        "The environment will provide the original query's DuckDB EXPLAIN ANALYZE. "
        "Inspect and refine candidates sequentially, then call submit exactly once.")
    return [{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': user}]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def iterative_tokenizer():
    """Use Ministral's native tool format with explicit response parsing."""
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION, padding_side='left', fix_mistral_regex=True)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.response_template = {
        'defaults': {'role': 'assistant'},
        'start_anchor': '[/INST]',
        'fields': {
            'tool_calls': {
                'open_pattern': r'\[TOOL_CALLS\](?P<name>[^\[]+)\[ARGS\]',
                'close_pattern': r'(?=\[TOOL_CALLS\]|</s>|$)',
                'repeats': True, 'content': 'json',
                'transform': {'type': 'function', 'function': {
                    'name': '{name}', 'arguments': '{content}'}},
            },
            'content': {'close_pattern': r'</s>', 'content': 'text'},
        },
    }
    return tokenizer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--max-steps', type=int, default=194)
    parser.add_argument('--golden-prepared-dir', type=Path, required=True)
    parser.add_argument('--resume-from-checkpoint', type=Path)
    parser.add_argument('--rollout-backend', choices=('vllm', 'transformers'), default='vllm')
    parser.add_argument('--train-hours', type=float, default=8)
    parser.add_argument('--db-dir', type=Path, default=Path('/tmp/iterative-grpo-dbs'))
    parser.add_argument('--local-run-dir', type=Path, default=Path('/tmp/iterative-grpo-local'))
    parser.add_argument('--output-dir', type=Path, default=Path('/artifacts/ministral-base-iterative-grpo-golden-v3'))
    parser.add_argument('--lora-rank', type=int, default=16)
    parser.add_argument('--learning-rate', type=float, default=1e-5)
    parser.add_argument('--verification-workers', type=int, default=2)
    parser.add_argument('--verification-timeout-s', type=float, default=60.0)
    parser.add_argument('--sql-wall-budget-s', type=float, default=300.0)
    parser.add_argument('--same-plan-penalty', type=float, choices=(0.5, 1.0, 2.0), default=1.0,
                        help='Magnitude of the negative reward for the same SQL AST or physical plan')
    parser.add_argument('--training-split', type=Path, default=V7_SPLIT)
    parser.add_argument('--query-indices', type=Path, help='Explicit ordered training-only query IDs for a controlled pilot')
    parser.add_argument('--rollout-generation-batch-size', type=int,
                        help='Optional smaller rollout batch; optimizer batch remains 16 trajectories')
    args = parser.parse_args()
    if args.sql_wall_budget_s <= 0 or args.verification_timeout_s <= 0 or args.max_steps < 1 or not 0 < args.train_hours <= 23:
        parser.error('--sql-wall-budget-s, --verification-timeout-s and --max-steps must be positive; --train-hours in (0, 23]')

    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model
    from transformers import AutoTokenizer, TrainerCallback
    from transformers import Mistral3ForConditionalGeneration
    from trl import GRPOConfig, GRPOTrainer
    from grpo_generation_memory import install_serial_transformers_generation
    install_serial_transformers_generation(GRPOTrainer)
    from grpo_timeout_termination import install_timeout_termination
    install_timeout_termination(GRPOTrainer)

    import colab_grpo as protocol
    from grpo_explain import training_inputs
    from duckrl import env, db
    from duckrl.sql_budget import SQLBudgetedIterativeRewriteEnv

    from grpo_golden import load_tasks
    expected = load_tasks(args.training_split)
    if args.query_indices:
        indices = json.loads(args.query_indices.read_text())
        if not indices or len(set(indices)) != len(indices):
            raise ValueError('Pilot query IDs must be a nonempty list without duplicates')
        by_id = {r['query_index']: r for r in expected}
        if any(index not in by_id for index in indices):
            raise ValueError('Pilot contains a query outside the selected golden training split')
        expected = [by_id[index] for index in indices]
    prepared_path = args.golden_prepared_dir / 'golden_tasks.jsonl'
    pool = read_jsonl(prepared_path)
    if args.query_indices:
        by_id = {r['query_index']: r for r in pool}
        if any(row['query_index'] not in by_id for row in expected):
            raise ValueError('Prepared tasks do not contain the requested pilot')
        pool = [by_id[row['query_index']] for row in expected]
    if [(r['query_index'], r['input_sha256']) for r in pool] != [(r['query_index'], r['input_sha256']) for r in expected]:
        raise ValueError('Prepared tasks do not cover the requested golden originals in order')
    manifest = json.loads((args.golden_prepared_dir / 'preparation.json').read_text())
    if checksum(prepared_path) != manifest['tasks_sha256']:
        raise ValueError('Prepared golden task checksum mismatch')
    local_rank = int(os.environ.get('LOCAL_RANK', '0'))
    torch.cuda.set_device(local_rank)
    from datetime import timedelta
    torch.distributed.init_process_group(backend='nccl', init_method='env://', timeout=timedelta(hours=2))
    env.configure(threads=2, memory_limit='12GB', verify_timeout_s=args.verification_timeout_s,
        sql_wall_budget_s=args.sql_wall_budget_s,
        orig_timeout_s=600.0, verify_workers=args.verification_workers,
        stream_results=True, exact_disk_comparison=True,
        lazy_original_analysis=True,
        max_cached_databases=2,
        allowed_read_directories=[str(args.golden_prepared_dir / 'fixtures'),
                                  str(BASE / 'duckdb/data/upstream')],
        **protocol.REWARD_SETTINGS)
    env.configure_iterative_reward(penalty=args.same_plan_penalty)
    for task in pool:
        env.register_task_dbs(str(task['query_index']), task['database'], task['database'], [])
    args.output_dir.mkdir(parents=True, exist_ok=True)
    analyses = {str(r['query_index']): r['explain_analyze'] for r in pool}
    skipped = {}
    pool_path = prepared_path

    tokenizer = iterative_tokenizer()
    records = []
    for task in pool:
        task_id = str(task['query_index'])
        messages = prompt_for(task['sql'])
        prompt_tokens = tokenizer.apply_chat_template(messages, tokenize=True,
            add_generation_prompt=True, return_dict=False)
        if len(prompt_tokens) > MAX_PROMPT_LENGTH:
            raise ValueError(f'Initial prompt exceeds {MAX_PROMPT_LENGTH} tokens: {task_id}')
        records.append({'prompt': messages, 'sql': task['sql'], 'task_id': task_id,
                        'explain_analyze': analyses[task_id]})
    # GRPO requires complete groups of four prompts. Pad only the final batch;
    # retain and report all originals, with explicitly marked padding repeats.
    real_prompt_count = len(records)
    while len(records) % PROMPTS_PER_UPDATE:
        records.append({**records[len(records) - real_prompt_count], 'batch_padding': True})
    dataset = Dataset.from_list(records)
    args.max_steps = len(records) // PROMPTS_PER_UPDATE

    from huggingface_hub import snapshot_download
    from ministral_sft_common import DOWNLOAD_IGNORE
    base_path = snapshot_download(MODEL, revision=REVISION, ignore_patterns=DOWNLOAD_IGNORE)
    model = Mistral3ForConditionalGeneration.from_pretrained(base_path,
        dtype=torch.bfloat16, device_map={'': local_rank}, attn_implementation='sdpa')
    # TRL's tool loop reads this from the top-level VLM config; Ministral stores
    # the language context limit inside text_config instead.
    model.config.max_position_embeddings = model.config.text_config.max_position_embeddings
    torch.manual_seed(0)
    model = get_peft_model(model, LoraConfig(r=args.lora_rank, lora_alpha=2 * args.lora_rank,
        lora_dropout=0.0, target_modules=r'.*language_model.*\.(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)$',
        task_type='CAUSAL_LM', bias='none'))
    model.config.use_cache = False
    model.config.text_config.use_cache = False
    model.print_trainable_parameters()
    run_log = args.output_dir / 'training_log.jsonl'
    started = time.monotonic()
    deadline_seconds = args.train_hours * 3600

    class ProgressCallback(TrainerCallback):
        def on_log(self, trainer_args, state, control, logs=None, **kwargs):
            if int(os.environ.get('RANK', '0')) == 0:
                with run_log.open('a') as stream:
                    stream.write(json.dumps({'step': state.global_step, **(logs or {})}) + '\n')

        def on_step_end(self, trainer_args, state, control, **kwargs):
            if state.global_step == 1 or state.global_step >= args.max_steps:
                control.should_save = True
            stop = torch.tensor(int(time.monotonic() - started >= deadline_seconds), device='cuda')
            torch.distributed.all_reduce(stop, op=torch.distributed.ReduceOp.MAX)
            if stop.item():
                control.should_training_stop = True
                control.should_save = True
            return control

        def on_save(self, trainer_args, state, control, **kwargs):
            if torch.distributed.get_rank() == 0:
                checkpoint = Path(trainer_args.output_dir) / f'checkpoint-{state.global_step}'
                count = min(state.global_step * PROMPTS_PER_UPDATE, real_prompt_count)
                interval_start = ((count - 1) // CHECKPOINT_EVERY_PROMPTS) * CHECKPOINT_EVERY_PROMPTS
                (checkpoint / 'completed_queries.json').write_text(json.dumps({
                    'optimizer_step': state.global_step,
                    'completed_training_prompts': min(state.global_step * PROMPTS_PER_UPDATE, real_prompt_count),
                    'rollouts_per_prompt': 4,
                    'cumulative_query_indices': [r['query_index'] for r in pool[:count]],
                    'interval_query_indices': [r['query_index'] for r in pool[interval_start:count]],
                    'golden_sha256': manifest['golden_sha256'],
                    'starting_policy': 'pinned base model with fresh zero-delta LoRA',
                    'starting_adapter_sha256': None,
                    'base_model': MODEL, 'base_revision': REVISION,
                    'validation_split': str(args.training_split / 'validation.jsonl'),
                    'same_plan_reward': -args.same_plan_penalty,
                }, indent=2) + '\n')
                import shutil
                saved = sorted(checkpoint.parent.glob('checkpoint-*'),
                               key=lambda p: int(p.name.split('-')[-1]))
                for previous in saved[:-2]:
                    step = int(previous.name.split('-')[-1])
                    if step * PROMPTS_PER_UPDATE % CHECKPOINT_EVERY_PROMPTS:
                        shutil.rmtree(previous)
            return control

    def final_submission_reward(environments, **kwargs):
        rewards = env.reward_env(environments, **kwargs)
        with (args.output_dir / f'final_rewards_rank{local_rank}.jsonl').open('a') as stream:
            for episode, reward in zip(environments, rewards):
                stream.write(json.dumps({'task_id': episode.task_id, 'reward': reward,
                    'outcome': episode.outcome, 'submitted_sql': episode.submitted,
                    'attempts': len(episode._candidate_sql),
                    'sql_wall_used_s': getattr(episode, '_sql_wall_used_s', None)}) + '\n')
        return rewards

    config = GRPOConfig(
        output_dir=str(args.output_dir / 'checkpoints'), seed=0, data_seed=0,
        loss_type='grpo', beta=0.0, num_generations=4,
        per_device_train_batch_size=1, gradient_accumulation_steps=16 // torch.distributed.get_world_size(),
        max_completion_length=MAX_COMPLETION_LENGTH,
        max_tool_calling_iterations=MAX_TOOL_CALLING_ITERATIONS,
        generation_batch_size=args.rollout_generation_batch_size,
        generation_kwargs={'prefill_chunk_size': 512} if args.rollout_backend == 'transformers' else None,
        mask_truncated_completions=True, temperature=1.0, top_p=1.0,
        shuffle_dataset=False, ddp_find_unused_parameters=False,
        learning_rate=args.learning_rate, lr_scheduler_type='constant', warmup_steps=0,
        max_steps=args.max_steps, bf16=True, gradient_checkpointing=True,
        use_vllm=args.rollout_backend == 'vllm', vllm_mode='colocate',
        vllm_tensor_parallel_size=1, vllm_gpu_memory_utilization=0.50,
        vllm_max_model_length=40960, vllm_enable_sleep_mode=True, vllm_model_impl='auto',
        logging_steps=1, log_completions=False, report_to='none',
        save_strategy='steps', save_steps=5,
        save_total_limit=None,
        remove_unused_columns=False)
    trainer = GRPOTrainer(model=model, args=config, train_dataset=dataset,
        processing_class=tokenizer, callbacks=[ProgressCallback()],
        reward_funcs=final_submission_reward, environment_factory=SQLBudgetedIterativeRewriteEnv)

    trainer.train(resume_from_checkpoint=str(args.resume_from_checkpoint) if args.resume_from_checkpoint else None)
    rank = int(os.environ.get('RANK', '0'))
    if rank == 0:
        adapter_dir = args.output_dir / 'adapter'
        trainer.model.save_pretrained(str(adapter_dir))
        receipt = {
            'experiment': args.output_dir.name, 'model_id': MODEL,
            'model_revision': REVISION, 'algorithm': 'GRPO',
            'starting_policy': 'pinned base model with fresh zero-delta LoRA',
                    'starting_adapter_sha256': None,
            'optimizer_steps': trainer.state.global_step, 'max_steps': args.max_steps,
            'train_seconds': time.monotonic() - started,
            'prompts_per_update': PROMPTS_PER_UPDATE, 'num_generations': 4,
            'training_pool_size': len(pool), 'training_pool_sha256': checksum(pool_path),
            'training_source': str(args.training_split / 'golden.jsonl'),
            'golden_queries': real_prompt_count, 'batch_padding_repeats': len(records) - real_prompt_count,
            'golden_sha256': manifest['golden_sha256'],
            'source_golden_sha256': manifest.get('source_golden_sha256', manifest['golden_sha256']),
            'verification_scope': 'exact result equivalence on each frozen golden benchmark fixture',
            'rewrite_verification_timeout_s': args.verification_timeout_s,
            'verification_timeout_terminates_trajectory': True,
            'sql_wall_budget_s': args.sql_wall_budget_s,
            'sql_wall_budget_scope': 'cumulative reset, tool calls, exact comparison and reward scoring; excludes model generation',
            'train_explain_analyze_sha256': checksum(prepared_path),
            'max_rewrite_attempts': MAX_REWRITE_ATTEMPTS,
            'reward': f'final submission only; same SQL AST or DuckDB physical plan = {-args.same_plan_penalty:g}; invalid, incomplete, inequivalent, or timeout = -2; otherwise 0.10 + 0.75 * speed + 0.15 * resources',
            'reward_settings': {**env.ITERATIVE_REWARD_SETTINGS, 'trivial_penalty': args.same_plan_penalty,
                                'same_plan_penalty': args.same_plan_penalty},
            'candidate_feedback': ['DuckDB profile', 'dev result comparison'],
            'explain_analyze_policy': 'original-duckdb-explain-analyze-v1',
            'rollouts': args.rollout_backend,
            'rollout_generation_batch_size': config.generation_batch_size,
            'transformers_decode_microbatch_size': 1 if args.rollout_backend == 'transformers' else None,
            'transformers_prefill_chunk_size': 512 if args.rollout_backend == 'transformers' else None,
            'gpu': torch.cuda.get_device_name(0),
            'world_size': int(os.environ.get('WORLD_SIZE', '1')),
            'timing_filter_skipped': skipped,
            'tasks_sha256': manifest['tasks_sha256'],
        }
        (args.output_dir / ('grpo_training.json' if trainer.state.global_step >= args.max_steps else 'grpo_progress.json')).write_text(json.dumps(receipt, indent=2) + '\n')
        print(json.dumps(receipt, indent=2), flush=True)


if __name__ == '__main__':
    main()
