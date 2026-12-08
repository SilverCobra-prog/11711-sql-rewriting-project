"""Score a policy in the iterative-GRPO tool loop it was trained in, greedily, on held-out queries.

Replays what TRL 1.18.2's GRPOTrainer does for each rollout of scripts/train_iterative_grpo.py
(environment_factory=SQLBudgetedIterativeRewriteEnv), with vLLM generation instead of training:

  prompt     prompt_for(sql) (system + user), with the environment's reset() text (the original
             query's DuckDB EXPLAIN ANALYZE) appended to the user message, as TRL does;
  tools      the environment's public methods (check_results, profile_query, submit), rendered by
             the chat template; tool calls parsed with the trainer's tokenizer response template
             (iterative_tokenizer(), so each turn parses only its own calls since the replay fix;
             checkpoint 185 was trained before it, when every earlier call was re-run each turn);
  turns      generate -> run every tool call -> append the tool results as token ids -> generate,
             at most MAX_TOOL_CALLING_ITERATIONS times; tool results count towards the
             MAX_COMPLETION_LENGTH budget; a tool error becomes {'error': ...} as in TRL;
  env        the training configuration: 3 candidates, 6 inspection calls, 60 s verification
             timeout, 300 s cumulative SQL budget, uninspected submissions rejected.

Differences from training, on purpose: greedy decoding (temperature 0, as every other evaluation
here) and held-out queries. Writes responses.jsonl (the submitted SQL, for evaluate_ministral_sft.py)
and episodes.jsonl (full transcripts, environment outcome and training reward).
"""
import inspect
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'duckrl')]

import ministral_sft_common as common

MAX_MODEL_LEN = 40960        # vllm_max_model_len of the training run
L4_MAX_MODEL_LEN = 20480     # FP8 on a 24 GB L4 has ~21k tokens of KV; prompt + 8192 budget still fits
EPISODES_AT_ONCE = 20        # each environment owns a DuckDB worker process
TOOL_THREADS = 4


def prepare_tasks(rows, split, out):
    """Fixtures and databases exactly as the golden training tasks were prepared (grpo_golden)."""
    specs = {r['query_index']: r for r in common.read_jsonl(split / 'execution_tasks.jsonl')}
    (out / 'tasks').mkdir(parents=True, exist_ok=True)
    tasks, failures = [], []
    for row in rows:
        receipt = out / 'tasks' / f"{row['query_index']}.json"
        if not receipt.exists():
            request = out / 'tasks' / f"{row['query_index']}.request.json"
            request.write_text(json.dumps({'row': row, 'spec': specs[row['query_index']], 'out': str(out)}))
            result = subprocess.run([sys.executable, str(ROOT / 'scripts/grpo_golden.py'), '--task', str(request)],
                                    capture_output=True, text=True, timeout=2400)
            if result.returncode or not receipt.exists():
                failures.append({'query_index': row['query_index'], 'error': result.stderr[-800:]})
                print('TOOLLOOP_PREP_ERROR', row['query_index'], result.stderr[-300:], flush=True)
                continue
        tasks.append(json.loads(receipt.read_text()))
    return tasks, failures


def tool_suffix_ids(tok, chat_template, tool_messages):
    """TRL GRPOTrainer._get_tool_suffix_ids (text tokenizer path)."""
    calls = [{'type': 'function', 'function': {'name': tool_messages[0]['name'], 'arguments': {}}}]
    dummy = [{'role': 'user', 'content': 'dummy'}, {'role': 'assistant', 'content': '', 'tool_calls': calls}]
    prefix = tok.apply_chat_template(dummy, add_generation_prompt=False, tokenize=True,
                                     chat_template=chat_template, return_dict=False)
    full = tok.apply_chat_template(dummy + tool_messages, add_generation_prompt=True, tokenize=True,
                                   chat_template=chat_template, return_dict=False)
    eos = [i for i, t in enumerate(prefix) if t == tok.eos_token_id]
    if eos:
        prefix = prefix[:eos[-1] + 1]
    if full[:len(prefix)] != prefix:
        raise ValueError('EOS-trimmed prefix ids are not a prefix of the full ids')
    return full[len(prefix):]


def environment_tools(instance):
    """GRPOTrainer: every public function of the environment class except reset/get_reward."""
    return [getattr(instance, name) for name, _ in inspect.getmembers(type(instance), predicate=inspect.isfunction)
            if name not in ('reset', 'get_reward') and not name.startswith('_')]


def run_tools(episode):
    """One tool round for an episode, as GRPOTrainer._tool_call_loop does."""
    tools = {t.__name__: t for t in episode['tools']}
    results = []
    for call in episode['completions'][-1]['tool_calls']:
        episode['tool_calls'] += 1
        if call.get('type') != 'function':
            episode['tool_failures'] += 1
            results.append((call.get('name', 'unknown'), {'error': f"Unsupported tool call type: {call.get('type')}"}))
            continue
        name = call['function']['name']
        try:
            if name not in tools:
                raise ValueError(f'Tool {name} not found.')
            results.append((name, tools[name](**call['function']['arguments'])))
        except Exception as error:
            episode['tool_failures'] += 1
            results.append((name, {'error': str(error)}))
    return [{'role': 'tool', 'name': name, 'content': result if isinstance(result, list) else str(result)}
            for name, result in results]


def run(args):
    global MAX_MODEL_LEN
    if args.quantization != 'none':
        MAX_MODEL_LEN = L4_MAX_MODEL_LEN
    from vllm import LLM, SamplingParams
    from vllm.inputs import TokensPrompt
    from trl.chat_template_utils import get_training_chat_template, is_chat_template_prefix_preserving, parse_response
    from duckrl import env
    from duckrl.sql_budget import SQLBudgetedIterativeRewriteEnv
    import grpo_common
    import train_iterative_grpo as trained

    split, out = Path(args.split), Path(args.out)
    work = Path(args.work)
    rows = [r for path in args.eval for r in common.read_jsonl(path)]
    eval_set = {r['query_index']: Path(path).stem for path in args.eval for r in common.read_jsonl(path)}
    if args.limit:
        rows = rows[:args.limit]
    tasks, failures = prepare_tasks(rows, split, work)

    env.configure(threads=2, memory_limit='12GB', verify_timeout_s=60.0, sql_wall_budget_s=300.0,
                  orig_timeout_s=600.0, verify_workers=2, stream_results=True, exact_disk_comparison=True,
                  lazy_original_analysis=True, max_cached_databases=2,
                  allowed_read_directories=[str(work / 'fixtures'), str(ROOT / 'benchmarks/duckdb/data/upstream')],
                  **grpo_common.REWARD_SETTINGS)
    env.configure_iterative_reward()
    for task in tasks:
        env.register_task_dbs(str(task['query_index']), task['database'], task['database'], [])

    tok = trained.iterative_tokenizer()
    chat_template = None if is_chat_template_prefix_preserving(tok) else get_training_chat_template(tok)
    llm = LLM(model=args.model_dir, tokenizer=args.model_dir, tokenizer_mode='hf', config_format='hf',
              load_format='safetensors', dtype='bfloat16', max_model_len=MAX_MODEL_LEN,
              gpu_memory_utilization=0.90 if args.quantization == 'none' else 0.94, limit_mm_per_prompt={'image': 0}, seed=0,
              **({'quantization': args.quantization} if args.quantization != 'none' else {}))
    budget = trained.MAX_COMPLETION_LENGTH

    def generate(id_lists, completed_lengths):
        params = [SamplingParams(temperature=0.0, seed=0, max_tokens=max(1, budget - used)) for used in completed_lengths]
        outputs = llm.generate([TokensPrompt(prompt_token_ids=ids) for ids in id_lists], params, use_tqdm=False)
        # A full budget is truncated exactly as TRL truncates post-tool tokens.
        return [list(o.outputs[0].token_ids)[:max(0, budget - used)] for o, used in zip(outputs, completed_lengths)]

    started = time.time()
    episodes_out, responses = [], []
    for start in range(0, len(tasks), EPISODES_AT_ONCE):
        batch = []
        for task in tasks[start:start + EPISODES_AT_ONCE]:
            instance = SQLBudgetedIterativeRewriteEnv()
            prompt = trained.prompt_for(task['sql'])
            episode = {'task': task, 'env': instance, 'tools': environment_tools(instance),
                       'tool_calls': 0, 'tool_failures': 0, 'iterations': 0, 'error': None}
            try:
                observation = instance.reset(sql=task['sql'], task_id=str(task['query_index']), explain_analyze='')
            except Exception as error:
                episode['error'] = f'reset: {type(error).__name__}: {error}'[:500]
                batch.append(episode)
                continue
            if observation is not None:
                prompt = prompt[:-1] + [{**prompt[-1], 'content': prompt[-1]['content'] + observation}]
            ids = tok.apply_chat_template(conversation=prompt, tools=episode['tools'], chat_template=chat_template,
                                          add_generation_prompt=True, tokenize=True, return_dict=True)['input_ids']
            episode.update(messages=prompt, prompt_ids=list(ids), completion_ids=[])
            batch.append(episode)
        live = [e for e in batch if e['error'] is None and len(e['prompt_ids']) < MAX_MODEL_LEN]
        for e in batch:
            if e['error'] is None and e not in live:
                e['error'] = f"prompt of {len(e['prompt_ids'])} tokens exceeds the context"
        first = generate([e['prompt_ids'] for e in live], [0] * len(live))
        for e, ids in zip(live, first):
            e['completion_ids'] = ids
            e['completions'] = [parse_response(tok, ids, prefix=e['prompt_ids'], tools=e['tools'])]
        with_tools = [e for e in live if e['completions'][-1].get('tool_calls')]
        iteration = 0
        with ThreadPoolExecutor(TOOL_THREADS) as pool:
            while with_tools and iteration < trained.MAX_TOOL_CALLING_ITERATIONS:
                snapshots = [(len(e['completions']), len(e['messages'])) for e in with_tools]
                for e in with_tools:
                    e['messages'].append(e['completions'][-1])
                for e, tool_messages in zip(with_tools, pool.map(run_tools, with_tools)):
                    e['messages'] += tool_messages
                    e['completions'] += tool_messages
                pct = [e['prompt_ids'] + e['completion_ids'] + tool_suffix_ids(tok, chat_template, _trailing_tools(e['completions']))
                       for e in with_tools]
                keep = []
                for e, ids, (n_completions, n_messages) in zip(with_tools, pct, snapshots):
                    if len(ids) - len(e['prompt_ids']) > budget or len(ids) >= MAX_MODEL_LEN:
                        del e['completions'][n_completions:]
                        del e['messages'][n_messages:]
                        e['overlong'] = True
                    else:
                        keep.append((e, ids))
                if not keep:
                    break
                post = generate([ids for _, ids in keep], [len(ids) - len(e['prompt_ids']) for e, ids in keep])
                for (e, ids), new in zip(keep, post):
                    e['completion_ids'] = ids[len(e['prompt_ids']):] + new
                    e['iterations'] += 1
                    if new:
                        e['completions'].append(parse_response(tok, new, prefix=ids, tools=e['tools']))
                iteration += 1
                with_tools = [e for e, _ in keep if e['completions'][-1].get('tool_calls')]
        for e in batch:
            instance, task = e['env'], e['task']
            if e['error'] is None:
                env.reward_env([instance])   # no submission -> -2, as in training
            submitted = getattr(instance, 'submitted', None)
            outcome = getattr(instance, 'outcome', '') if e['error'] is None else 'error'
            # The SQL the agent would hand back: its submission, unless the episode was cut off by a
            # verification timeout (then submitted is only the candidate being checked).
            final = submitted if submitted is not None and outcome != 'verification_timeout' else ''
            responses.append({'eval_set': eval_set[task['query_index']], 'query_index': task['query_index'],
                              'dataset': task['dataset'], 'query_id': task['query_id'],
                              'input_sha256': task['input_sha256'], 'prompt_tokens': len(e.get('prompt_ids', [])),
                              'completion_tokens': len(e.get('completion_ids', [])),
                              'finish_reason': outcome or 'none', 'text': final})
            episodes_out.append({'query_index': task['query_index'], 'query_id': task['query_id'],
                                 'outcome': outcome, 'reward': getattr(instance, 'reward', None),
                                 'submitted_sql': submitted, 'candidates': len(getattr(instance, '_candidate_sql', ())),
                                 'tool_calls': e['tool_calls'], 'tool_failures': e['tool_failures'],
                                 'iterations': e['iterations'], 'overlong': e.get('overlong', False),
                                 'completion_tokens': len(e.get('completion_ids', [])),
                                 'sql_wall_used_s': getattr(instance, '_sql_wall_used_s', None), 'error': e['error'],
                                 'transcript': e.get('completions', [])})
            try:
                instance._shutdown()
            except Exception:
                pass
        print(f'TOOLLOOP {len(responses)}/{len(tasks)} episodes', flush=True)

    common.write_jsonl(out, responses)
    common.write_jsonl(out.with_name('episodes.jsonl'), [json.loads(json.dumps(e, default=str)) for e in episodes_out])
    rewards = [e['reward'] for e in episodes_out if e['reward'] is not None]
    outcomes = {}
    for e in episodes_out:
        key = e['outcome'].split(':')[0].split('=')[0] if e['outcome'] else 'none'
        outcomes[key] = outcomes.get(key, 0) + 1
    out.with_suffix('.receipt.json').write_text(json.dumps({
        'model_dir': args.model_dir, 'serving_quantization': args.quantization, 'episodes': len(responses),
        'preparation_failures': failures, 'seconds': round(time.time() - started, 1), 'temperature': 0.0,
        'max_completion_length': budget, 'max_tool_calling_iterations': trained.MAX_TOOL_CALLING_ITERATIONS,
        'max_model_len': MAX_MODEL_LEN, 'chat_template': 'trl training template' if chat_template else 'tokenizer',
        'mean_training_reward': sum(rewards) / len(rewards) if rewards else None, 'outcomes': outcomes,
        'tool_calls': sum(e['tool_calls'] for e in episodes_out),
        'tool_failures': sum(e['tool_failures'] for e in episodes_out),
    }, indent=2))
    print('GENERATION_DONE', len(responses), 'episodes', flush=True)


def _trailing_tools(messages):
    tail = []
    for message in reversed(messages):
        if message['role'] != 'tool':
            break
        tail.insert(0, message)
    return tail
