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

PROMPTS_PER_UPDATE = 4  # four Modal workers x one prompt each
CHECKPOINT_EVERY_PROMPTS = 200
MAX_REWRITE_ATTEMPTS = 3
MAX_TOOL_CALLING_ITERATIONS = 7  # 3 x (profile + result check), then submit
MAX_COMPLETION_LENGTH = 8192
MAX_PROMPT_LENGTH = 4096
V7_SPLIT = BASE / 'splits/v7'
from ministral_sft_common import MODEL, REVISION


def load_v7_tpc_training_tasks():
    """Load the new v7 train split, restricted to schemas this GRPO env can score."""
    summary_path = V7_SPLIT / 'summary.json'
    summary = json.loads(summary_path.read_text())
    train_path = V7_SPLIT / 'train.jsonl'
    test_path = V7_SPLIT / 'test.jsonl'
    if checksum(train_path) != summary['manifest_sha256']['train.jsonl']:
        raise ValueError('v7 training split checksum differs from its summary manifest')
    if checksum(test_path) != summary['manifest_sha256']['test.jsonl']:
        raise ValueError('v7 test split checksum differs from its summary manifest')
    all_train = read_jsonl(train_path)
    if len(all_train) != summary['totals']['train']:
        raise ValueError('v7 train split row count differs from its summary')
    tasks = [row for row in all_train
        if row['dataset'] == 'sqlstorm' and row['schema'] in ('tpch', 'tpcds')]
    if not tasks or any(digest(row['sql']) != row['input_sha256'] for row in tasks):
        raise ValueError('v7 TPC task rows are empty or differ from their SQL hashes')
    held_out = held_out_signatures(read_jsonl(test_path))
    leakage = assert_no_held_out_overlap(tasks, held_out, 'v7 OOD test split')
    validation_path = V7_SPLIT / 'validation.jsonl'
    if checksum(validation_path) != summary['manifest_sha256']['validation.jsonl']:
        raise ValueError('v7 validation split checksum differs from its summary manifest')
    assert_no_held_out_overlap(tasks, held_out_signatures(read_jsonl(validation_path)),
        'v7 validation split')
    return tasks, {
        'tasks_sha256': checksum(train_path),
        'source_train_rows': len(all_train),
        'supported_tpc_train_rows': len(tasks),
        'source_manifest_sha256': checksum(summary_path),
        'ood_leakage_check': leakage,
    }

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
    parser.add_argument('--sft-adapter', type=Path, required=True)
    parser.add_argument('--max-steps', type=int, default=50)
    parser.add_argument('--train-hours', type=float, default=8)
    parser.add_argument('--db-dir', type=Path, default=Path('/tmp/iterative-grpo-dbs'))
    parser.add_argument('--local-run-dir', type=Path, default=Path('/tmp/iterative-grpo-local'))
    parser.add_argument('--output-dir', type=Path, default=Path('/artifacts/ministral-sftall-iterative-grpo-v1'))
    parser.add_argument('--lora-rank', type=int, default=16)
    parser.add_argument('--learning-rate', type=float, default=1e-5)
    parser.add_argument('--verification-workers', type=int, default=2)
    args = parser.parse_args()
    if args.max_steps < 1 or not 0 < args.train_hours <= 12:
        parser.error('--max-steps must be positive and --train-hours in (0, 12]')

    import torch
    from datasets import Dataset
    from peft import PeftModel
    from transformers import AutoTokenizer, TrainerCallback
    from transformers import Mistral3ForConditionalGeneration
    from trl import GRPOConfig, GRPOTrainer

    import colab_grpo as protocol
    from grpo_explain import training_inputs
    from duckrl import env, db

    tasks, manifest = load_v7_tpc_training_tasks()
    local_rank = int(os.environ.get('LOCAL_RANK', '0'))
    torch.cuda.set_device(local_rank)
    from datetime import timedelta
    torch.distributed.init_process_group(backend='nccl', init_method='env://', timeout=timedelta(hours=2))
    args.db_dir = args.db_dir / f'rank-{local_rank}'
    args.local_run_dir = args.local_run_dir / f'rank-{local_rank}'
    sets = {kind: db.build_tpc(str(args.db_dir / kind), kind)
            for kind in ('tpch', 'tpcds')}
    env.configure(threads=2, memory_limit='4GB', verify_timeout_s=None,
        orig_timeout_s=60.0, verify_workers=args.verification_workers,
        **protocol.REWARD_SETTINGS)
    env.configure_iterative_reward()
    for task in tasks:
        databases = sets[task['schema']]
        env.register_task_dbs(str(task['query_index']), databases['dev'],
            databases['timing'], databases['verify'])

    pool_payload = [None]
    if torch.distributed.get_rank() == 0:
        pool, skipped = protocol.timing_pool(
            tasks, sets, args.max_steps * PROMPTS_PER_UPDATE, env)
        pool_payload[0] = (pool, skipped)
    torch.distributed.broadcast_object_list(pool_payload, src=0)
    pool, skipped = pool_payload[0]
    args.local_run_dir.mkdir(parents=True, exist_ok=True)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    pool_path = args.local_run_dir / 'train_pool.jsonl'
    pool_path.write_text(''.join(json.dumps({k: t[k] for k in
        ('query_index', 'schema', 'input_sha256', 'timing_db_seconds')}) + '\n' for t in pool))
    analysis_payload = [None]
    if torch.distributed.get_rank() == 0:
        analysis_payload[0] = training_inputs(
            pool, sets, env, args.local_run_dir / 'train_explain_analyze.jsonl')
    torch.distributed.broadcast_object_list(analysis_payload, src=0)
    analyses = analysis_payload[0]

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
    dataset = Dataset.from_list(records)

    model = Mistral3ForConditionalGeneration.from_pretrained(MODEL, revision=REVISION,
        dtype=torch.bfloat16, device_map={'': local_rank}, attn_implementation='sdpa')
    # TRL's tool loop reads this from the top-level VLM config; Ministral stores
    # the language context limit inside text_config instead.
    model.config.max_position_embeddings = model.config.text_config.max_position_embeddings
    model = PeftModel.from_pretrained(model, str(args.sft_adapter), is_trainable=True)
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
            stop = torch.tensor(int(time.monotonic() - started >= deadline_seconds), device='cuda')
            torch.distributed.all_reduce(stop, op=torch.distributed.ReduceOp.MAX)
            if stop.item():
                control.should_training_stop = True
            return control

        def on_save(self, trainer_args, state, control, **kwargs):
            if torch.distributed.get_rank() == 0:
                checkpoint = Path(trainer_args.output_dir) / f'checkpoint-{state.global_step}'
                (checkpoint / 'completed_queries.json').write_text(json.dumps({
                    'optimizer_step': state.global_step,
                    'completed_training_prompts': state.global_step * PROMPTS_PER_UPDATE,
                    'rollouts_per_prompt': 4,
                    'starting_adapter_sha256': checksum(args.sft_adapter / 'adapter_model.safetensors'),
                    'base_model': MODEL, 'base_revision': REVISION,
                    'validation_split': 'benchmarks/splits/v7/validation.jsonl',
                }, indent=2) + '\n')
            return control

    def final_submission_reward(environments, **kwargs):
        rewards = env.reward_env(environments, **kwargs)
        with (args.output_dir / f'final_rewards_rank{local_rank}.jsonl').open('a') as stream:
            for episode, reward in zip(environments, rewards):
                stream.write(json.dumps({'task_id': episode.task_id, 'reward': reward,
                    'outcome': episode.outcome, 'submitted_sql': episode.submitted,
                    'attempts': len(episode._candidate_sql)}) + '\n')
        return rewards

    config = GRPOConfig(
        output_dir=str(args.output_dir / 'checkpoints'), seed=0, data_seed=0,
        loss_type='grpo', beta=0.0, num_generations=4,
        per_device_train_batch_size=1, gradient_accumulation_steps=16 // torch.distributed.get_world_size(),
        max_completion_length=MAX_COMPLETION_LENGTH,
        max_tool_calling_iterations=MAX_TOOL_CALLING_ITERATIONS,
        mask_truncated_completions=True, temperature=1.0, top_p=1.0,
        shuffle_dataset=False, ddp_find_unused_parameters=False,
        learning_rate=args.learning_rate, lr_scheduler_type='constant', warmup_steps=0,
        max_steps=args.max_steps, bf16=True, gradient_checkpointing=True,
        use_vllm=False, logging_steps=1, log_completions=False, report_to='none',
        save_strategy='steps', save_steps=CHECKPOINT_EVERY_PROMPTS // PROMPTS_PER_UPDATE,
        save_total_limit=None,
        remove_unused_columns=False)
    trainer = GRPOTrainer(model=model, args=config, train_dataset=dataset,
        processing_class=tokenizer, callbacks=[ProgressCallback()],
        reward_funcs=final_submission_reward, environment_factory=env.IterativeRewriteEnv)

    trainer.train()
    rank = int(os.environ.get('RANK', '0'))
    if rank == 0:
        adapter_dir = args.output_dir / 'adapter'
        trainer.model.save_pretrained(str(adapter_dir))
        receipt = {
            'experiment': 'ministral-sftall-iterative-grpo-v1', 'model_id': MODEL,
            'model_revision': REVISION, 'algorithm': 'GRPO',
            'starting_adapter_sha256': checksum(args.sft_adapter / 'adapter_model.safetensors'),
            'optimizer_steps': trainer.state.global_step, 'max_steps': args.max_steps,
            'train_seconds': time.monotonic() - started,
            'prompts_per_update': PROMPTS_PER_UPDATE, 'num_generations': 4,
            'training_pool_size': len(pool), 'training_pool_sha256': checksum(pool_path),
            'training_source': 'benchmarks/splits/v7/train.jsonl',
            'source_train_rows': manifest['source_train_rows'],
            'supported_tpc_train_rows': manifest['supported_tpc_train_rows'],
            'source_manifest_sha256': manifest['source_manifest_sha256'],
            'ood_leakage_check': manifest['ood_leakage_check'],
            'train_explain_analyze_sha256': sha256(args.local_run_dir / 'train_explain_analyze.jsonl'),
            'max_rewrite_attempts': MAX_REWRITE_ATTEMPTS,
            'reward': 'final submission only; same SQL AST or DuckDB physical plan = -1; invalid, incomplete, inequivalent, or timeout = -2; otherwise 0.10 + 0.75 * speed + 0.15 * resources',
            'reward_settings': env.ITERATIVE_REWARD_SETTINGS,
            'candidate_feedback': ['DuckDB profile', 'dev result comparison'],
            'explain_analyze_policy': 'original-duckdb-explain-analyze-v1',
            'rollouts': 'Transformers generation; distributed GRPO across Modal cluster',
            'gpu': torch.cuda.get_device_name(0),
            'world_size': int(os.environ.get('WORLD_SIZE', '1')),
            'timing_filter_skipped': skipped,
            'tasks_sha256': manifest['tasks_sha256'],
        }
        (args.output_dir / 'grpo_training.json').write_text(json.dumps(receipt, indent=2) + '\n')
        print(json.dumps(receipt, indent=2), flush=True)


if __name__ == '__main__':
    main()
