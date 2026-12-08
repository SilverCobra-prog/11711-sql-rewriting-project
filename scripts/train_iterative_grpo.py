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
    # The parser reads the decoded prefix + new tokens and keeps only what follows the LAST
    # anchor. After a tool round TRL passes the whole rollout as the prefix, and Ministral's
    # template never writes another [/INST] (results go in [TOOL_RESULTS]...[/TOOL_RESULTS]),
    # so with '[/INST]' alone every earlier tool call was parsed, and executed, again on each
    # later turn. Anchoring on [/TOOL_RESULTS] too makes each turn parse only its own output.
    tokenizer.response_template = {
        'defaults': {'role': 'assistant'},
        'start_anchor': ['[/INST]', '[/TOOL_RESULTS]'],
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


def patch_trl_vllm_fp8_rollouts():
    """Serve QLoRA rollouts from the colocated vLLM as online FP8, synced through vLLM's reload.

    TRL would start vLLM with in-flight bitsandbytes 4-bit and push the merged NF4 parameters as
    they are (packed 4-bit bytes), but vLLM 0.34 no longer has bitsandbytes. Instead vLLM starts as
    online per-tensor FP8 (14 GB of weights; Marlin W8A16 kernels on an A100), and every sync sends
    each linear weight as BF16 dequant(NF4) + LoRA delta, without merging into (and re-rounding)
    the NF4 base, inside vLLM's layerwise reload, which re-quantizes each layer once all of its
    weights have arrived.
    """
    import bitsandbytes as bnb
    from peft.tuners.lora import LoraLayer
    import torch
    from trl.generation import vllm_generation as tv

    tv.is_bitsandbytes_available = lambda: False   # no quantization='bitsandbytes'
    _LLM = tv.LLM
    # vLLM 0.34's extensible KV cache caps torch's allocator for the whole process (about 29 GiB of
    # 40 here), which starves the trainer sharing the process even while vLLM sleeps; a plain KV
    # cache is released on sleep and leaves training the rest of the GPU.
    tv.LLM = lambda *a, **kw: _LLM(*a, **{**kw, 'quantization': 'fp8_per_tensor',
                                          'enable_extensible_kv_cache': False})
    # Level 1 keeps a CPU copy of every weight and buffer through the optimizer step instead of
    # discarding them (level 2), so anything a sync does not overwrite keeps its value.
    _sleep = _LLM.sleep
    _LLM.sleep = lambda self, level=1, **kw: _sleep(self, level=1, **kw)

    @torch.no_grad()
    def bf16_weights(self):
        model = self.model
        lora_of = {name + '.base_layer.weight': module for name, module in model.named_modules()
                   if isinstance(module, LoraLayer)}
        for name, param in model.named_parameters():
            if model.prefix in name:   # LoRA A/B: folded into their base weight below
                continue
            weight = param.data
            if isinstance(param, bnb.nn.Params4bit):
                weight = bnb.functional.dequantize_4bit(weight, param.quant_state).float()
            if (lora := lora_of.get(name)) is not None and lora.active_adapters:
                weight = weight.float() + sum(lora.get_delta_weight(a).float() for a in lora.active_adapters)
            vllm_name = self._fix_param_name_to_vllm(name.removeprefix('base_model.model.').replace('.base_layer', ''))
            yield vllm_name, weight.to(torch.bfloat16) if weight.is_floating_point() else weight

    def sync_weights(self):
        assert self.mode == 'colocate'
        if self.enable_sleep_mode:
            tv.empty_cache()
            self.llm.wake_up(tags=['weights'])
            self._llm_weights_sleeping = False
        # vLLM's in-place reload: start_reload, load_weights, finish_reload (re-quantize), then reset
        # the encoder and multimodal caches derived from the old weights.
        runner = self.llm.llm_engine.model_executor.driver_worker.model_runner
        runner.reload_weights(weights_iterator=bf16_weights(self), is_checkpoint_format=True)
        self.llm.reset_prefix_cache()

    tv.VLLMGeneration.sync_weights = sync_weights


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
    parser.add_argument('--query-set', type=Path,
                        help='train only on these golden queries (JSONL with query_index), in that order')
    parser.add_argument('--limit-queries', type=int, help='first N queries of the set (smoke runs)')
    parser.add_argument('--same-plan-penalty', type=float, default=1.0,
                        help='reward for a submission with the same SQL AST or DuckDB physical plan is minus this')
    parser.add_argument('--model-dir', type=Path, help='local copy of the pinned base model (default: HF cache)')
    parser.add_argument('--vllm-gpu-memory-utilization', type=float,
                        help='default 0.50 (BF16, as the 8-GPU run); 0.65 with nf4, so a 40 GB A100 keeps KV cache '
                             'for the 40,960-token context beside the 4-bit training model')
    parser.add_argument('--experiment', default='ministral-base-iterative-grpo-golden-v3')
    parser.add_argument('--quantization', choices=('none', 'nf4'), default='none',
                        help='nf4: QLoRA, a 4-bit NF4 base (BF16 compute) for training; the colocated vLLM gets '
                             'the dequantized NF4 + LoRA weights each step and serves them as online per-tensor FP8 '
                             '(Marlin W8A16 on Ampere). Fits a 40 GB A100; none (BF16) needs about 80-96 GB.')
    parser.add_argument('--max-sampling-logp-difference', type=float, default=0.5,
                        help='stop if the mean per-token |vLLM - training| log-probability gap exceeds this '
                             '(rollout weights out of sync with the trained model)')
    args = parser.parse_args()
    if args.sql_wall_budget_s <= 0 or args.verification_timeout_s <= 0 or args.max_steps < 1 or not 0 < args.train_hours <= 23:
        parser.error('--sql-wall-budget-s, --verification-timeout-s and --max-steps must be positive; --train-hours in (0, 23]')

    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model
    from transformers import AutoTokenizer, TrainerCallback
    from transformers import Mistral3ForConditionalGeneration
    from trl import GRPOConfig, GRPOTrainer
    from grpo_timeout_termination import install_timeout_termination
    install_timeout_termination(GRPOTrainer)

    import colab_grpo as protocol
    from grpo_explain import training_inputs
    from duckrl import env, db
    from duckrl.sql_budget import SQLBudgetedIterativeRewriteEnv

    from grpo_golden import load_tasks, query_set_indices
    indices = query_set_indices(args.query_set, args.limit_queries) if args.query_set else None
    expected = load_tasks(indices)
    prepared_path = args.golden_prepared_dir / 'golden_tasks.jsonl'
    pool = read_jsonl(prepared_path)
    if [(r['query_index'], r['input_sha256']) for r in pool] != [(r['query_index'], r['input_sha256']) for r in expected]:
        raise ValueError('Prepared tasks do not match the requested v7 golden originals in order')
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
    # Same AST and same plan share the penalty, so identical SQL never scores above a rewrite
    # that only reaches the same plan. Set on CFG before the reward is configured: every
    # episode reset (in the spawned SQL worker too) reapplies configure_iterative_reward().
    env.configure(iterative_same_plan_penalty=args.same_plan_penalty)
    env.configure_iterative_reward()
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
    base_path = str(args.model_dir) if args.model_dir else snapshot_download(MODEL, revision=REVISION, ignore_patterns=DOWNLOAD_IGNORE)
    if args.vllm_gpu_memory_utilization is None:
        args.vllm_gpu_memory_utilization = 0.65 if args.quantization == 'nf4' else 0.50
    quantization = None
    if args.quantization == 'nf4':
        from transformers import BitsAndBytesConfig
        # As the SFT QLoRA: every linear layer in NF4 with double quantization except the
        # precision-sensitive output head.
        quantization = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
            bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16,
            llm_int8_skip_modules=['lm_head'])
        patch_trl_vllm_fp8_rollouts()
    model = Mistral3ForConditionalGeneration.from_pretrained(base_path,
        dtype=torch.bfloat16, device_map={'': local_rank}, attn_implementation='sdpa',
        **({'quantization_config': quantization} if quantization else {}))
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
            # Rollouts must come from the policy being trained. A large gap between vLLM's and the
            # trainer's token log-probabilities means the vLLM weights are wrong (e.g. lost in a sync).
            gap = (logs or {}).get('sampling/sampling_logp_difference/mean')
            if gap is not None and gap > args.max_sampling_logp_difference:
                raise RuntimeError(f'vLLM rollouts are out of sync with the trained model: mean per-token '
                                   f'log-probability gap {gap:.3f} > {args.max_sampling_logp_difference} at step '
                                   f'{state.global_step}')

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
                    'validation_split': 'benchmarks/splits/v7/validation.jsonl',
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
        mask_truncated_completions=True, temperature=1.0, top_p=1.0,
        shuffle_dataset=False, ddp_find_unused_parameters=False,
        learning_rate=args.learning_rate, lr_scheduler_type='constant', warmup_steps=0,
        max_steps=args.max_steps, bf16=True, gradient_checkpointing=True,
        use_vllm=args.rollout_backend == 'vllm', vllm_mode='colocate',
        vllm_tensor_parallel_size=1, vllm_gpu_memory_utilization=args.vllm_gpu_memory_utilization,
        vllm_max_model_length=40960, vllm_enable_sleep_mode=True, vllm_model_impl='auto',
        logging_steps=1, log_completions=False, report_to='none',
        save_strategy='steps', save_steps=5,
        save_total_limit=None,
        gradient_checkpointing_kwargs={'use_reentrant': False},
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
            'experiment': args.experiment, 'model_id': MODEL,
            'model_revision': REVISION, 'algorithm': 'GRPO',
            'starting_policy': 'pinned base model with fresh zero-delta LoRA',
                    'starting_adapter_sha256': None,
            'optimizer_steps': trainer.state.global_step, 'max_steps': args.max_steps,
            'train_seconds': time.monotonic() - started,
            'prompts_per_update': PROMPTS_PER_UPDATE, 'num_generations': 4,
            'training_pool_size': len(pool), 'training_pool_sha256': checksum(pool_path),
            'training_source': 'benchmarks/splits/v7/golden.jsonl',
            'query_set': str(args.query_set) if args.query_set else None,
            'query_set_sha256': checksum(args.query_set) if args.query_set else None,
            'limit_queries': args.limit_queries,
            'tool_call_parsing': 'start_anchor [/INST] or [/TOOL_RESULTS]: each turn parses only its own tool calls',
            'golden_queries': real_prompt_count, 'batch_padding_repeats': len(records) - real_prompt_count,
            'golden_sha256': manifest['golden_sha256'],
            'verification_scope': 'exact result equivalence on each frozen golden benchmark fixture',
            'rewrite_verification_timeout_s': args.verification_timeout_s,
            'verification_timeout_terminates_trajectory': True,
            'sql_wall_budget_s': args.sql_wall_budget_s,
            'sql_wall_budget_scope': 'cumulative reset, tool calls, exact comparison and reward scoring; excludes model generation',
            'train_explain_analyze_sha256': checksum(prepared_path),
            'max_rewrite_attempts': MAX_REWRITE_ATTEMPTS,
            'reward': (f'final submission only; same SQL AST or DuckDB physical plan = {-args.same_plan_penalty:g}; '
                       'invalid, incomplete, inequivalent, or timeout = -2; otherwise 0.10 + 0.75 * speed + 0.15 * resources'),
            'same_plan_penalty': args.same_plan_penalty,
            'quantization': ('QLoRA: NF4 base with double quantization, BF16 compute, lm_head unquantized; '
                             'vLLM rollouts as online per-tensor FP8 of dequant(NF4) + LoRA, synced each step '
                             'through vLLM layerwise reload; sleep level 1')
                            if args.quantization == 'nf4' else 'none (BF16 base and vLLM)',
            'reward_settings': {k: getattr(env.CFG, k) for k in (*env.ITERATIVE_REWARD_SETTINGS, 'iterative_same_plan_penalty')},
            'candidate_feedback': ['DuckDB profile', 'dev result comparison'],
            'explain_analyze_policy': 'original-duckdb-explain-analyze-v1',
            'rollouts': args.rollout_backend,
            'gpu': torch.cuda.get_device_name(0),
            'world_size': int(os.environ.get('WORLD_SIZE', '1')),
            'timing_filter_skipped': skipped,
            'tasks_sha256': manifest['tasks_sha256'],
        }
        (args.output_dir / ('grpo_training.json' if trainer.state.global_step >= args.max_steps else 'grpo_progress.json')).write_text(json.dumps(receipt, indent=2) + '\n')
        print(json.dumps(receipt, indent=2), flush=True)


if __name__ == '__main__':
    main()
