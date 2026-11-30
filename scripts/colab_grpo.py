"""GRPO-trained Qwen3.5-9B: Colab training, adapter merge, and the frozen test-pass protocol.

Actions (all run on the Colab GPU VM except `import`):
  train   GRPO with 3 sampled rewrites per training prompt, LoRA on the NF4-loaded model.
          Reward: duckrl.env.score on per-schema DuckDB databases built on the VM.
  merge   Add the LoRA deltas to the released checkpoint shards, keeping its layout, so the
          test pass serves the trained weights through the unchanged vLLM NF4 path.
  prepare Freeze the 1,121-case test prompts with original EXPLAIN ANALYZE inputs.
  import  Copy saved test-pass responses into a local run directory for evaluation.

The test pass itself is colab_vllm_zero_shot.py --grpo, which imports this module as its protocol.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import time

from grpo_common import (BASE, EXPERIMENT, MAX_COMPLETION_TOKENS, MODEL, NUM_GENERATIONS,
    REVISION, REWARD_SETTINGS, REWARD_VERSION, INPUT_POLICY, TEST_ANALYSES, ROOT, TASK_MANIFEST, TASKS, assert_no_held_out_overlap, checksum, checkpoint_key_for,
    digest, held_out_signatures, lora_targets, prompt_content, read_jsonl)

TRAINING_RECEIPT = 'grpo_training.json'
QUANTIZATION = 'bitsandbytes-nf4-double-quant'
PROMPTS_PER_UPDATE = 4                 # x NUM_GENERATIONS = 12 completions per optimizer step
TIMING_LIMIT_S = 10.0                  # originals slower than this on the timing DB are skipped


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + f'.{os.getpid()}.part')
    part.write_text(json.dumps(value, indent=2, default=str) + '\n'); part.replace(path)


def load_tasks():
    manifest = json.loads(TASK_MANIFEST.read_text())
    if checksum(TASKS) != manifest['tasks_sha256']:
        raise ValueError('Frozen GRPO training tasks changed')
    tasks = read_jsonl(TASKS)
    if len(tasks) != manifest['tasks'] or any(digest(t['sql']) != t['input_sha256'] for t in tasks):
        raise ValueError('GRPO task manifest differs from its rows')
    assert_no_held_out_overlap(tasks, test_signatures(), 'frozen test set (zero-shot inputs)')
    return tasks, manifest


def test_signatures():
    """Signatures of the frozen test set: exactly the inputs of the zero-shot run."""
    split = BASE / 'splits/v1'
    if checksum(split / 'test.jsonl') != json.loads((split / 'summary.json').read_text())['manifest_sha256']['test.jsonl']:
        raise ValueError('Frozen test manifest changed')
    return held_out_signatures(read_jsonl(split / 'test.jsonl'))


# ----------------------------------------------------------------------------
# Training
# ----------------------------------------------------------------------------

def build_databases(db_dir):
    sys.path.insert(0, str(ROOT / 'duckrl'))
    from duckrl import db
    sets = {kind: db.build_tpc(str(Path(db_dir) / kind), kind) for kind in ('tpch', 'tpcds')}
    receipt = {kind: {Path(p).name: checksum(p) for p in [s['dev'], s['timing'], *s['verify']]}
               for kind, s in sets.items()}
    return sets, receipt


def timing_pool(tasks, sets, needed, env):
    """Keep tasks in frozen order whose original runs on the timing DB within the limit."""
    pool, skipped = [], Counter()
    for task in tasks:
        if len(pool) >= needed:
            break
        cur = env._db(sets[task['schema']]['timing']).cursor()
        try:
            _, seconds = env._run(cur, task['sql'], TIMING_LIMIT_S)
        except Exception as error:  # duckdb.InterruptException is a duckdb.Error subclass
            skipped['timeout' if 'INTERRUPT' in type(error).__name__.upper() else 'error'] += 1
            continue
        pool.append({**task, 'timing_db_seconds': round(seconds, 6)})
    if len(pool) < needed:
        raise ValueError(f'Only {len(pool)} usable training tasks for {needed} prompts')
    return pool, dict(skipped)


def make_reward(env, log_path, max_tokens):
    import duckdb
    from blind_rewrite_pass import extract_candidate

    reward_call = 0
    def sql_rewrite_reward(completions, task_id, sql, completion_ids=None, log_metric=None, **_):
        nonlocal reward_call
        reward_call += 1
        rewards, outcomes, details = [None] * len(completions), Counter(), [None] * len(completions)
        candidates, slots = [], []
        ids = completion_ids if completion_ids is not None else [None] * len(completions)
        with duckdb.connect() as con:
            for index, (completion, task, original, tokens) in enumerate(zip(completions, task_id, sql, ids)):
                text = completion[-1]['content'] if isinstance(completion, list) else completion
                # Same parser as the test pass; a completion cut off by the token cap is incomplete.
                stop = 'max_tokens' if tokens is not None and len(tokens) >= max_tokens else 'end_turn'
                try:
                    candidate = extract_candidate({'stopReason': stop, 'output': {'message': {
                        'content': [{'text': text}]}}}, con, original)
                except (ValueError, duckdb.Error) as error:
                    rewards[index] = env.BAD_OUTPUT_REWARD
                    outcomes['unparsed_or_incomplete'] += 1
                    details[index] = {'task_id': str(task), 'stop': stop, 'reward': env.BAD_OUTPUT_REWARD, 'outcome': 'unparsed_or_incomplete',
                                      'reason': f'{type(error).__name__}: {error}'[:500], 'completion': text}
                    continue
                slots.append(index)
                candidates.append((str(task), original, candidate))
                details[index] = {'task_id': str(task), 'stop': stop, 'completion': text}
        for index, (reward, why) in zip(slots, env.score_batch(candidates)):
            rewards[index] = reward
            outcome = 'improved_or_slower' if why.startswith('speedup=') else why.split(':')[0].split('@')[0]
            outcomes[outcome] += 1
            details[index].update(reward=reward, outcome=outcome, reason=why[:500])
        if any(r is None for r in rewards):
            raise ValueError('Completion/task columns have different lengths')
        if log_metric is not None:
            for name, count in outcomes.items():
                log_metric('outcome/' + name, count / len(rewards))
        with open(log_path, 'a') as log:
            log.write(json.dumps({'utc': now(), 'rewards': rewards, 'outcomes': dict(outcomes)}) + '\n')
        # Every scored completion (training prompts only), to diagnose parse/validity failures.
        with open(Path(log_path).with_name('completion_log.jsonl'), 'a') as log:
            for index, row in enumerate(details):
                log.write(json.dumps({'utc': now(), 'reward_call': reward_call, 'sample_index': index, **row}) + '\n')
        return rewards
    return sql_rewrite_reward


def train(run, train_dir, max_steps, train_hours, db_dir, lora_rank, learning_rate,
          vllm_rollouts=False, verification_workers=2, vllm_probe=False, pilot=None):
    import importlib.metadata
    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoTokenizer, BitsAndBytesConfig, Qwen3_5ForCausalLM, TrainerCallback
    from trl import GRPOConfig, GRPOTrainer
    sys.path.insert(0, str(ROOT / 'duckrl'))
    from duckrl import env

    run.mkdir(parents=True, exist_ok=True); train_dir.mkdir(parents=True, exist_ok=True)
    if (run / TRAINING_RECEIPT).exists():
        raise ValueError('Training already finished for this run; use a new work directory')
    pilot = pilot or {}
    generations = int(pilot.get('generations', NUM_GENERATIONS))
    completion_tokens = int(pilot.get('max_completion_tokens', MAX_COMPLETION_TOKENS))
    context_limit = int(pilot.get('context_limit', 4096))
    if not 0 < completion_tokens < context_limit:raise ValueError('Invalid generation/context budget')
    input_mode = pilot.get('input_mode', 'explain')
    if input_mode not in ('sql', 'explain') or pilot.get('reward_mode', 'current') not in ('current', 'speed'):
        raise ValueError('Unknown pilot configuration')
    from grpo_small_common import microbatch, speed_only_reward
    batch_size, accumulation = microbatch(generations, pilot.get('train_microbatch_size'))
    tasks, manifest = load_tasks()
    sets, db_receipt = build_databases(db_dir)
    env.configure(threads=2, memory_limit='4GB', verify_timeout_s=None, orig_timeout_s=60.0,
                  verify_workers=verification_workers, **REWARD_SETTINGS)
    if pilot.get('reward_mode') == 'speed':
        env.configure(correct_bonus=0.0, w_speed=1.0, w_resource=0.0)
        env.speed_reward = speed_only_reward
    for task in tasks:
        s = sets[task['schema']]
        env.register_task_dbs(str(task['query_index']), s['dev'], s['timing'], s['verify'])
    pool, skipped = timing_pool(tasks, sets, int(pilot.get('unique_training_prompts', max_steps * PROMPTS_PER_UPDATE)), env)
    pool_rows = ''.join(json.dumps({k: t[k] for k in ('query_index', 'schema', 'input_sha256',
                                                      'timing_db_seconds')}) + '\n' for t in pool)
    previous_pool = run / 'train_pool.jsonl'
    if previous_pool.exists() and [json.loads(l)['query_index'] for l in previous_pool.read_text().splitlines()] \
            != [t['query_index'] for t in pool]:
        raise ValueError('Training pool differs from the interrupted run; use a new work directory')
    previous_pool.write_text(pool_rows)
    from grpo_explain import training_inputs
    analysis_inputs = training_inputs(pool, sets, env, run / 'train_explain_analyze.jsonl')
    from grpo_common import instruction
    def sql_prompt(sql):
        return [{'role': 'user', 'content': instruction() + '\n<sql>\n' + sql + '\n</sql>'}]
    dataset = Dataset.from_list([{'prompt': sql_prompt(t['sql']) if input_mode == 'sql' else
                                  [{'role': 'user', 'content': prompt_content(t['sql'], analysis_inputs[str(t['query_index'])])}],
                                  'sql': t['sql'], 'task_id': str(t['query_index'])} for t in pool])
    # Last guard on exactly what the trainer will see: no index, SQL or query family of the
    # frozen test set (the zero-shot inputs) may reach a prompt or reward.
    leakage_check = assert_no_held_out_overlap(
        [{'query_index': int(r['task_id']), 'sql': r['sql']} for r in dataset], test_signatures(),
        'frozen test set (zero-shot inputs)')

    tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION, padding_side='left')
    from grpo_explain import fit_training_prompt
    if input_mode == 'explain':
        dataset = dataset.map(lambda row: {'prompt': fit_training_prompt(row['sql'],
            analysis_inputs[row['task_id']], tokenizer, completion_tokens, context_limit)})
    for row in dataset:
        ids = tokenizer.apply_chat_template(row['prompt'], tokenize=True, add_generation_prompt=True,
            enable_thinking=False, return_dict=False)
        if len(ids) + completion_tokens > context_limit:
            raise ValueError('Pilot prompt exceeds unchanged context budget')
    prompt_rows = ''.join(json.dumps({'task_id': row['task_id'], 'input_sha256': digest(row['sql']),
        'messages': row['prompt']}) + '\n' for row in dataset)
    frozen_prompts = run / 'train_prompt_inputs.jsonl'
    if frozen_prompts.exists() and frozen_prompts.read_text() != prompt_rows:
        raise ValueError('Frozen training prompt inputs changed on resume')
    frozen_prompts.write_text(prompt_rows)
    model = Qwen3_5ForCausalLM.from_pretrained(MODEL, revision=REVISION,
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
            bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16),
        dtype=torch.bfloat16, device_map={'': 0})
    from grpo_vllm import rollout_options, audit_sync, validate_probe, install_adapter_sync, benchmark_rollouts, engine_overrides
    if vllm_rollouts:
        from huggingface_hub import snapshot_download
        model.name_or_path = snapshot_download(MODEL, revision=REVISION)
    config = GRPOConfig(
        output_dir=str(train_dir / 'checkpoints'), seed=0, data_seed=0,
        loss_type='grpo', beta=0.0, num_generations=generations,
        per_device_train_batch_size=batch_size, gradient_accumulation_steps=accumulation,
        max_completion_length=completion_tokens, mask_truncated_completions=True,
        temperature=1.0, top_p=1.0, shuffle_dataset=False,
        chat_template_kwargs={'enable_thinking': False},
        learning_rate=learning_rate, lr_scheduler_type='constant', warmup_steps=0,
        max_steps=max_steps, bf16=True, gradient_checkpointing=True,
        **rollout_options(vllm_rollouts, context_limit=context_limit), logging_steps=1, log_completions=False, report_to='none',
        save_strategy='steps', save_steps=int(pilot.get('save_steps', 10)), save_total_limit=int(pilot.get('save_total_limit', 2)), remove_unused_columns=False)
    peft_config = LoraConfig(r=lora_rank, lora_alpha=2 * lora_rank, lora_dropout=0.0,
                             target_modules='all-linear', task_type='CAUSAL_LM')
    deadline = time.monotonic() + train_hours * 3600 if train_hours and train_hours > 0 else None

    class Budget(TrainerCallback):
        def on_log(self, args, state, control, logs=None, **kwargs):
            with open(run / 'training_log.jsonl', 'a') as log:
                log.write(json.dumps({'step': state.global_step, 'utc': now(), **(logs or {})}) + '\n')

        def on_step_end(self, args, state, control, **kwargs):
            progress = {'step': state.global_step, 'max_steps': max_steps,
                        'training_elapsed_seconds': time.monotonic() - started,
                        'process_peak_cuda_allocated_bytes': torch.cuda.max_memory_allocated(), 'updated_utc': now()}
            save(run / 'training_progress.json', progress)
            with (run / 'training_steps.jsonl').open('a') as stream:
                stream.write(json.dumps(progress) + '\n')
            if deadline is not None and time.monotonic() > deadline:
                control.should_training_stop = True   # wall-clock budget; keep the adapter so far

    if vllm_rollouts:
        install_adapter_sync(run, audit_base=vllm_probe)
    trainer = GRPOTrainer(model=model, args=config, train_dataset=dataset, processing_class=tokenizer,
                          peft_config=peft_config, callbacks=[Budget()],
                          reward_funcs=make_reward(env, run / 'reward_log.jsonl', completion_tokens))
    from grpo_vllm import adapter_hash
    initial_adapter_sha256 = adapter_hash({n: p for n, p in trainer.model.named_parameters() if 'lora_' in n})
    started = time.monotonic()
    if vllm_rollouts:
        audit_sync(trainer, run)
    # Resume after a disconnected session from the newest saved checkpoint (every 10 steps).
    resume = any((train_dir / 'checkpoints').glob('checkpoint-*'))
    trainer.train(resume_from_checkpoint=True if resume else None)
    if vllm_probe:
        validate_probe(run)
    adapter = train_dir / 'adapter'
    trainer.model.save_pretrained(str(adapter))
    weights = adapter / 'adapter_model.safetensors'
    software = {n: importlib.metadata.version(n) for n in
                ('trl', 'peft', 'transformers', 'torch', 'accelerate', 'datasets', 'bitsandbytes', 'duckdb')}
    receipt = {'experiment': EXPERIMENT, 'model_id': MODEL, 'model_revision': REVISION,
        'algorithm': 'GRPO', 'num_generations': generations, 'prompts_per_update': PROMPTS_PER_UPDATE,
        'pilot': pilot, 'initial_adapter_sha256': initial_adapter_sha256,
        'optimizer_steps': trainer.state.global_step, 'max_steps': max_steps,
        'stopped_by_wall_clock': trainer.state.global_step < max_steps, 'train_hours_limit': train_hours,
        'train_seconds': time.monotonic() - started, 'prompts_seen': trainer.state.global_step * PROMPTS_PER_UPDATE,
        'gpu': torch.cuda.get_device_name(0), 'software': software,
        'config': {'loss_type': 'grpo', 'beta': 0.0, 'learning_rate': learning_rate, 'lora_rank': lora_rank,
                   'lora_alpha': 2 * lora_rank, 'target_modules': 'all-linear', 'base_quantization': QUANTIZATION,
                   'compute_dtype': 'bfloat16', 'temperature': 1.0, 'max_completion_tokens': completion_tokens,'context_limit':context_limit,
                   'thinking': False, 'prompt': INPUT_POLICY if input_mode == 'explain' else 'sql-only',
                   'per_device_train_batch_size': batch_size, 'gradient_accumulation_steps': accumulation,
                   'effective_reward_weights': {'correct_bonus': env.CFG.correct_bonus, 'speed': env.CFG.w_speed, 'resource': env.CFG.w_resource},
                   'train_explain_analyze_sha256': checksum(run / 'train_explain_analyze.jsonl'),
                   'train_prompt_inputs_sha256': checksum(run / 'train_prompt_inputs.jsonl'),
                   'reward': ('speed-only clipped log2 with neutral band; bad=-2, copy/plan=0' if pilot.get('reward_mode') == 'speed' else 'duckrl.env.score; -2 unparsed/incomplete/invalid/non-equivalent/timeout, '
                             '0 unchanged AST or plan, else 0.10 + 0.75 speed + 0.15 resources'),
                   'reward_version': REWARD_VERSION if pilot.get('reward_mode') != 'speed' else 'pilot_speed_log2', 'reward_settings': REWARD_SETTINGS,
                   'verification_timeout_seconds': None, 'completion_length_penalty': False},
        'vllm_rollouts': vllm_rollouts, 'verification_workers': verification_workers,
        'vllm_engine_overrides': engine_overrides() if vllm_rollouts else None,
        'resumed_from_checkpoint': resume, 'test_set_leakage_check': leakage_check,
        'tasks_sha256': manifest['tasks_sha256'], 'train_pool_sha256': checksum(run / 'train_pool.jsonl'),
        'train_pool_size': len(pool), 'timing_filter_skipped': skipped, 'timing_limit_seconds': TIMING_LIMIT_S,
        'databases': db_receipt, 'adapter_sha256': checksum(weights),
        'adapter_config_sha256': checksum(adapter / 'adapter_config.json'), 'finished_utc': now()}
    save(run / TRAINING_RECEIPT, receipt)
    if vllm_probe:
        benchmark_rollouts(trainer, tokenizer, dataset, run)
    print(json.dumps({k: receipt[k] for k in ('optimizer_steps', 'train_seconds', 'adapter_sha256')}), flush=True)


# ----------------------------------------------------------------------------
# Merge the adapter into the released checkpoint layout
# ----------------------------------------------------------------------------

def merge(train_dir, merged_dir):
    import torch
    from huggingface_hub import snapshot_download
    from safetensors import safe_open
    from safetensors.torch import load_file, save_file
    adapter = train_dir / 'adapter'
    done = merged_dir / 'grpo_merge.json'
    if done.exists() and json.loads(done.read_text())['adapter_sha256'] == checksum(adapter / 'adapter_model.safetensors'):
        print('Merged weights for this adapter already exist', flush=True)
        return json.loads(done.read_text())
    config = json.loads((adapter / 'adapter_config.json').read_text())
    if config.get('use_rslora') or config.get('use_dora') or config.get('modules_to_save'):
        raise ValueError('Only plain LoRA adapters can be merged here')
    scale = config['lora_alpha'] / config['r']
    lora = load_file(str(adapter / 'adapter_model.safetensors'))
    modules = lora_targets(lora)
    source = Path(snapshot_download(MODEL, revision=REVISION))
    shards = sorted(source.glob('*.safetensors'))
    keys = {}
    for shard in shards:
        with safe_open(str(shard), 'pt') as f:
            keys.update({k: shard.name for k in f.keys()})
    targets = {module: checkpoint_key_for(module, keys) for module in modules}
    if len(set(targets.values())) != len(targets):
        raise ValueError('Two adapter modules map to one checkpoint weight')
    merged_dir.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        if item.suffix != '.safetensors':
            shutil.copy2(item.resolve(), merged_dir / item.name)
    applied = 0
    for shard in shards:
        with safe_open(str(shard), 'pt') as f:
            metadata = f.metadata()
        tensors = load_file(str(shard))
        for module, key in targets.items():
            if keys[key] != shard.name:
                continue
            a = lora[modules[module]['A']].float(); b = lora[modules[module]['B']].float()
            weight = tensors[key]
            if weight.shape != (b.shape[0], a.shape[1]):
                raise ValueError(f'Adapter shape differs from {key}')
            tensors[key] = (weight.float() + scale * (b @ a)).to(weight.dtype)
            applied += 1
        save_file(tensors, str(merged_dir / shard.name), metadata=metadata)
    if applied != len(targets):
        raise ValueError('Not every adapter module was merged')
    receipt = {'base_model': MODEL, 'base_revision': REVISION, 'adapter_sha256': checksum(adapter / 'adapter_model.safetensors'),
               'merged_modules': applied, 'scale': scale, 'layout': 'released checkpoint shards and names',
               'shards': {s.name: checksum(merged_dir / s.name) for s in shards}, 'merged_utc': now()}
    save(merged_dir / 'grpo_merge.json', receipt)
    print(json.dumps({k: receipt[k] for k in ('merged_modules', 'scale')}), flush=True)
    return receipt


# ----------------------------------------------------------------------------
# Test-pass protocol (used by colab_vllm_zero_shot.py --grpo)
# ----------------------------------------------------------------------------

def training_receipt(run):
    path = run / TRAINING_RECEIPT
    if not path.exists():
        raise ValueError('GRPO training receipt missing; train before the test pass')
    receipt = json.loads(path.read_text())
    if receipt.get('experiment') != EXPERIMENT or receipt.get('num_generations') != NUM_GENERATIONS:
        raise ValueError('Training receipt belongs to another experiment')
    return receipt


def prepare(run):
    from sagemaker_zero_shot import prepare as prepare_zero
    trained = training_receipt(run)
    # The same frozen query population, with original-query EXPLAIN ANALYZE appended.
    # Keys include the full prompt and adapter, isolating earlier SQL-only experiments.
    inputs, zero_requests, original = prepare_zero(run / '_frozen-input-reference')
    from grpo_explain import load_test_inputs
    # Freeze original-only observations; candidate outputs cannot alter these prompts.
    context_path = run / 'test_explain_analyze.jsonl'
    if not context_path.exists():
        if not TEST_ANALYSES.exists():
            raise ValueError('Collect original EXPLAIN ANALYZE test inputs on the baseline Mac first; see GRPO_EXPLAIN_INPUT.md')
        shutil.copy2(TEST_ANALYSES, context_path)
    analyses = load_test_inputs(context_path, inputs)
    requests = {}
    for row in inputs:
        body = {'model': MODEL, 'messages': [{'role': 'user', 'content': prompt_content(row['input_sql'], analyses[row['input_sha256']])}],
                'temperature': 0.0, 'max_tokens': 8192, 'seed': 0,
                'chat_template_kwargs': {'enable_thinking': False},
                'stream': True, 'stream_options': {'include_usage': True}}
        key = digest(json.dumps({'revision': REVISION, 'adapter_sha256': trained['adapter_sha256'],
                                 'body': body}, sort_keys=True))
        row['request_key'] = key
        row['task']['executed_path'] = str(run / 'original-inputs' / f'{row["query_index"]:06d}.sql')
        requests.setdefault(key, {'request_key': key, 'input_sql': row['input_sql'],
                                  'input_sha256': row['input_sha256'], 'request': body})
    for name, rows in [('inputs.jsonl', inputs), ('requests.jsonl', requests.values())]:
        content = ''.join(json.dumps(r) + '\n' for r in rows)
        target = run / name
        if target.exists() and target.read_text() != content:
            raise ValueError('Existing GRPO test input changed: ' + name)
        target.write_text(content)
    receipt = {**original, 'experiment': EXPERIMENT, 'shot_count': 0,
               'grpo_num_generations': NUM_GENERATIONS, 'adapter_sha256': trained['adapter_sha256'],
               'grpo_optimizer_steps': trained['optimizer_steps'],
               'input_policy': INPUT_POLICY, 'test_explain_analyze_sha256': checksum(context_path),
               **{n + '_sha256': checksum(run / n) for n in ('inputs.jsonl', 'requests.jsonl')}}
    save(run / 'prepare.json', receipt)
    protocol = {'experiment': EXPERIMENT, 'model_id': MODEL, 'model_revision': REVISION,
                'quantization': QUANTIZATION, 'compute_dtype': 'float16', 'shot_count': 0,
                'rewrite_attempt': 1, 'max_new_tokens': 8192, 'context_limit': 32768,
                'test_manifest_sha256': receipt['test_manifest_sha256'],
                'grpo_num_generations': NUM_GENERATIONS, 'adapter_sha256': trained['adapter_sha256'],
                'grpo_reward_version': REWARD_VERSION, 'input_policy': INPUT_POLICY,
                'test_explain_analyze_sha256': checksum(context_path)}
    path = run / 'colab_protocol.json'
    if path.exists() and json.loads(path.read_text()) != protocol:
        raise ValueError('Existing GRPO protocol differs')
    save(path, protocol)
    (run / 'responses').mkdir(exist_ok=True)
    return inputs, list(requests.values()), receipt


def record_extra(prepared):
    return {'adapter_sha256': prepared['adapter_sha256'], 'grpo_num_generations': NUM_GENERATIONS}


def engine_model(run):
    """(weights, revision) for vLLM: the merged checkpoint written by `merge`."""
    merged = Path(os.environ.get('GRPO_MERGED_DIR', '/content/grpo-merged'))
    receipt = json.loads((merged / 'grpo_merge.json').read_text())
    if receipt['adapter_sha256'] != training_receipt(run)['adapter_sha256']:
        raise ValueError('Merged weights come from a different adapter')
    return str(merged), None


def validate_record(row, record):
    expected = {'request_key': row['request_key'], 'input_sha256': row['input_sha256'], 'model_id': MODEL,
                'model_revision': REVISION, 'experiment': EXPERIMENT, 'shot_count': 0,
                'grpo_num_generations': NUM_GENERATIONS}
    if any(record.get(k) != v for k, v in expected.items()) or not record.get('adapter_sha256'):
        raise ValueError('GRPO response provenance differs')
    if record['status'] == 'generated' and digest(record['candidate_sql']) != record['candidate_sha256']:
        raise ValueError('GRPO candidate checksum changed')


def publish(run, requests, records=None, export=True):
    from blind_rewrite_pass import export_candidates
    adapter = training_receipt(run)['adapter_sha256']
    outcomes = Counter()
    for row in requests:
        path = run / 'responses' / (row['request_key'] + '.json')
        record = records.get(row['request_key']) if records is not None else \
            json.loads(path.read_text()) if path.exists() else None
        if record is None:
            continue
        validate_record(row, record)
        if record['adapter_sha256'] != adapter:
            raise ValueError('Response from a different adapter')
        outcomes[record['status']] += 1
    save(run / 'generation_progress.json', {'experiment': EXPERIMENT, 'updated_utc': now(), 'queries': 1121,
         'unique_requests': len(requests), 'saved_requests': sum(outcomes.values()), 'outcomes': dict(outcomes)})
    print(json.dumps({'saved_requests': sum(outcomes.values()), 'outcomes': dict(outcomes)}), flush=True)
    if export:
        export_candidates(run)
    return sum(outcomes.values()) == len(requests)


def import_results(source, run):
    if source.resolve() == run.resolve():
        raise ValueError('Import source and destination must differ')
    run.mkdir(parents=True, exist_ok=True)
    for name in (TRAINING_RECEIPT, 'train_pool.jsonl', 'training_log.jsonl', 'reward_log.jsonl', 'completion_log.jsonl',
                 'train_explain_analyze.jsonl', 'train_prompt_inputs.jsonl', 'test_explain_analyze.jsonl'):
        if (source / name).exists():
            if (run / name).exists() and checksum(run / name) != checksum(source / name):
                raise ValueError('Refusing to replace a different training record: ' + name)
            shutil.copy2(source / name, run / name)
    _, requests, _ = prepare(run)
    if json.loads((source / 'colab_protocol.json').read_text()) != json.loads((run / 'colab_protocol.json').read_text()):
        raise ValueError('Imported GRPO protocol differs')
    if read_jsonl(source / 'requests.jsonl') != requests:
        raise ValueError('Imported GRPO prompts differ')
    for row in requests:
        src = source / 'responses' / (row['request_key'] + '.json')
        if not src.exists():
            continue
        validate_record(row, json.loads(src.read_text()))
        dst = run / 'responses' / src.name
        if dst.exists() and checksum(src) != checksum(dst):
            raise ValueError('Refusing to replace a saved GRPO outcome')
        shutil.copy2(src, dst)
    if publish(run, requests):
        save(run / 'generation_complete.json', {'phase': 'complete',
             **json.loads((run / 'colab_protocol.json').read_text())})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=['train', 'merge', 'prepare', 'import'])
    parser.add_argument('--work-dir', type=Path, default=BASE / 'results' / EXPERIMENT)
    parser.add_argument('--train-dir', type=Path, default=Path('/content/grpo-train'))
    parser.add_argument('--merged-dir', type=Path, default=Path('/content/grpo-merged'))
    parser.add_argument('--db-dir', type=Path, default=Path('/content/grpo-dbs'))
    parser.add_argument('--max-steps', type=int, default=50)
    parser.add_argument('--train-hours', type=float, default=2.5)
    parser.add_argument('--lora-rank', type=int, default=16)
    parser.add_argument('--learning-rate', type=float, default=1e-5)
    parser.add_argument('--vllm-rollouts', action='store_true')
    parser.add_argument('--vllm-probe', action='store_true')
    parser.add_argument('--verification-workers', type=int, default=2)
    parser.add_argument('--source', type=Path)
    args = parser.parse_args()
    run = args.work_dir.resolve()
    if args.action == 'train':
        if args.max_steps < 1 or not 0 < args.train_hours <= 6:
            parser.error('--max-steps must be positive and --train-hours in (0, 6]')
        if args.verification_workers < 1 or (args.vllm_probe and not args.vllm_rollouts):
            parser.error('verification workers must be positive; a vLLM probe requires --vllm-rollouts')
        train(run, args.train_dir, args.max_steps, args.train_hours, args.db_dir, args.lora_rank, args.learning_rate,
              args.vllm_rollouts, args.verification_workers, args.vllm_probe)
    elif args.action == 'merge':
        merge(args.train_dir, args.merged_dir)
    elif args.action == 'prepare':
        prepare(run)
    else:
        if not args.source:
            parser.error('import requires --source')
        import_results(args.source, run)


if __name__ == '__main__':
    main()
