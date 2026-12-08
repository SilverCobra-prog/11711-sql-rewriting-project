"""Single-turn GRPO for Ministral 3 14B on the Colab VM: reward-penalty smoke tests.

One rewrite per prompt, in exactly the zero-shot format of the SFT and validation runs
(`<s>[INST]{instruction + <sql>}[/INST]`, answer = SQL only), so results compare directly
with val_base. Each optimizer step samples GROUP rewrites for each of PROMPTS_PER_STEP
training queries, scores them with duckrl.env (DuckDB TPC-H/TPC-DS databases built on
the VM), normalizes rewards within each group and takes one policy-gradient step on the
LoRA adapter (GRPO with a single update per batch, beta = 0, like the earlier Colab runs).

Reward (duckrl.env.score with the v3 settings, except the penalty under test):
  -2         unparsable, truncated, invalid, not equivalent on any database, or timeout
  -penalty   equivalent but the same AST or the same physical plan as the original
             (the original returned unchanged, or an edit DuckDB optimizes away)
  otherwise  0.10 + 0.75 * speed + 0.15 * resources

The plan fingerprint is normalized here so that renaming table aliases cannot dodge the
same-plan penalty: duckrl's fingerprint keeps qualified column names (for example
ORDER BY "x.g" vs "t.g"), so an alias-only rewrite of a query with ORDER BY otherwise
scores as a new plan. Only this run's process is patched; duckrl itself is unchanged.
"""
import json
import math
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'duckrl'))
import ministral_sft_common as common  # noqa: E402

GROUP = 4                    # rewrites sampled per prompt (GRPO group size)
PROMPTS_PER_STEP = 4         # 16 scored rewrites per optimizer step
MAX_NEW_TOKENS = 2048        # validation completions: median 379 tokens, max 2,622
TIMING_LIMIT_S = 10.0        # originals slower than this on the timing DB are skipped
GRPO = {'learning_rate': 1e-5, 'lora_r': 16, 'lora_alpha': 32, 'lora_dropout': 0.0, 'beta': 0.0,
        'temperature': 1.0, 'top_p': 1.0, 'max_grad_norm': 1.0, 'seed': 11711, 'group': GROUP,
        'prompts_per_step': PROMPTS_PER_STEP, 'max_new_tokens': MAX_NEW_TOKENS,
        'loss': 'per-sequence mean token log-prob x group-normalized advantage; truncated rewrites masked'}
# v3 reward settings (scripts/grpo_common.py), with both penalties replaced by the one under test.
BASE_REWARD = {'bonus_requires_benefit': False, 'resource_benefit_min': 0.1}
QUALIFIER = re.compile(r'\b(?:[A-Za-z_][\w$]*\.)+([A-Za-z_][\w$]*)\b')


def extract_sql(text):
    """The rewrite as scripts/evaluate_ministral_sft.py reads it: the reply or its fenced block."""
    import duckdb
    text = (text or '').strip()
    fence = re.fullmatch(r'```(?:sql)?\s*\n([\s\S]*?)\n```', text, re.I) or \
        re.search(r'```(?:sql)?\s*\n([\s\S]*?)\n```', text, re.I)
    sql = (fence[1] if fence else text).strip()
    if not sql:
        raise ValueError('empty response')
    statements = duckdb.connect().extract_statements(sql)
    if not statements or any(str(s.type) not in ('StatementType.SELECT', 'StatementType.EXPLAIN') for s in statements):
        raise ValueError('not a read-only SELECT')
    return sql


def patch_plan_fingerprint(env):
    """Drop table/alias qualifiers from column references in the plan fingerprint."""
    original = env.plan_fingerprint
    if getattr(original, 'alias_normalized', False):
        return
    def fingerprint(cur, sql):
        return QUALIFIER.sub(r'\1', original(cur, sql))
    fingerprint.alias_normalized = True
    env.plan_fingerprint = fingerprint


def configure_env(env, penalty, verify_workers=2):
    env.configure(threads=2, memory_limit='4GB', verify_timeout_s=None, orig_timeout_s=60.0,
                  verify_workers=verify_workers, trivial_penalty=penalty, same_plan_penalty=penalty,
                  **BASE_REWARD)
    patch_plan_fingerprint(env)


def score_texts(env, items):
    """items: (task_id, original_sql, text, truncated) -> [(reward, outcome)] in order."""
    results, candidates, slots = [None] * len(items), [], []
    for i, (task, original, text, truncated) in enumerate(items):
        if truncated:
            results[i] = (env.BAD_OUTPUT_REWARD, 'truncated'); continue
        try:
            sql = extract_sql(text)
        except Exception as error:
            results[i] = (env.BAD_OUTPUT_REWARD, 'unparsed: ' + str(error)[:80]); continue
        candidates.append((str(task), original, sql)); slots.append(i)
    for i, (reward, why) in zip(slots, env.score_batch(candidates)):
        results[i] = (reward, why)
    return results


def outcome_kind(why):
    return 'scored' if why.startswith('speedup=') else why.split(':')[0].split('@')[0]


def advantages(rewards):
    mean = sum(rewards) / len(rewards)
    std = math.sqrt(sum((r - mean) ** 2 for r in rewards) / len(rewards))
    return [0.0 if std < 1e-6 else (r - mean) / (std + 1e-4) for r in rewards]


def timing_pool(env, tasks, sets, needed):
    pool, skipped = [], Counter()
    for task in tasks:
        if len(pool) >= needed:
            break
        cur = env._db(sets[task['schema']]['timing']).cursor()
        try:
            _, seconds = env._run(cur, task['sql'], TIMING_LIMIT_S)
        except Exception as error:
            skipped['timeout' if 'INTERRUPT' in type(error).__name__.upper() else 'error'] += 1
            continue
        finally:
            cur.close()
        pool.append({**task, 'timing_db_seconds': round(seconds, 6)})
    if len(pool) < needed:
        raise ValueError(f'Only {len(pool)} usable training tasks for {needed} prompts')
    return pool, dict(skipped)


def train(args):
    import torch
    from duckrl import db, env
    import colab_ministral_sft as sft

    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    started_all = time.time()
    tasks = common.read_jsonl(args.tasks)
    held = {r['query_index'] for name in ('eval_test271.jsonl', 'eval_golden_val100.jsonl')
            for r in common.read_jsonl(common.DATA_DIR / name)} if common.DATA_DIR.exists() else set()
    if {t['query_index'] for t in tasks} & held:
        raise ValueError('GRPO training tasks overlap the test or validation set')
    if any(set(t) & {'rewrite_sql', 'target_sql'} for t in tasks):
        raise ValueError('Reference rewrites must not reach GRPO')
    sets = {kind: db.build_tpc(str(Path(args.db_dir) / kind), kind) for kind in ('tpch', 'tpcds')}
    configure_env(env, args.penalty)
    for t in tasks:
        s = sets[t['schema']]
        env.register_task_dbs(str(t['query_index']), s['dev'], s['timing'], s['verify'])
    steps = args.max_steps
    pool, skipped = timing_pool(env, tasks, sets, steps * PROMPTS_PER_STEP)
    common.write_jsonl(out / 'train_pool.jsonl', [{k: t[k] for k in ('query_index', 'schema', 'input_sha256',
                                                                     'timing_db_seconds')} for t in pool])
    print(f'GRPO pool: {len(pool)} tasks (skipped {skipped}); penalty {args.penalty}', flush=True)

    tok = sft.tokenizer(args.model_dir)
    random.seed(GRPO['seed']); torch.manual_seed(GRPO['seed'])
    model = sft.load_qlora(args.model_dir, lora_dropout=GRPO['lora_dropout'])
    trainable = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=GRPO['learning_rate'], weight_decay=0.0)
    log = (out / 'grpo_log.jsonl').open('w')
    completions = (out / 'completion_log.jsonl').open('w')
    deadline = started_all + args.train_hours * 3600
    step = 0
    for step in range(1, steps + 1):
        batch = pool[(step - 1) * PROMPTS_PER_STEP: step * PROMPTS_PER_STEP]
        prompts = [sft.prompt_ids(tok, t['sql']) for t in batch]
        rows = [p for p in prompts for _ in range(GROUP)]
        t0 = time.time()
        model.eval()
        samples = []
        # One prompt's group at a time: on a 24 GB L4 a 16-sequence batch runs out of memory in
        # attention (SDPA expands the 8 KV heads to 32 during prefill). No padding is needed.
        for p in prompts:
            ids = torch.tensor([p] * GROUP, device='cuda')
            with torch.no_grad():
                generated = model.generate(input_ids=ids, attention_mask=torch.ones_like(ids), do_sample=True,
                    temperature=GRPO['temperature'], top_p=GRPO['top_p'], top_k=0,
                    max_new_tokens=MAX_NEW_TOKENS, eos_token_id=sft.EOS, pad_token_id=sft.EOS, use_cache=True)
            for row in generated[:, len(p):].tolist():
                truncated = sft.EOS not in row
                comp = row if truncated else row[:row.index(sft.EOS) + 1]
                samples.append((comp, truncated, tok.decode([x for x in comp if x != sft.EOS])))
            del generated, ids
            torch.cuda.empty_cache()
        gen_seconds = time.time() - t0

        t1 = time.time()
        items = [(batch[i // GROUP]['query_index'], batch[i // GROUP]['sql'], text, truncated)
                 for i, (_, truncated, text) in enumerate(samples)]
        scored = score_texts(env, items)
        reward_seconds = time.time() - t1
        rewards = [r for r, _ in scored]
        adv = [a for g in range(PROMPTS_PER_STEP) for a in advantages(rewards[g * GROUP:(g + 1) * GROUP])]

        t2 = time.time()
        model.train()
        used = [i for i, (comp, truncated, _) in enumerate(samples) if not truncated and adv[i] != 0.0]
        total_loss = 0.0
        for i in used:
            p, c = rows[i], samples[i][0]
            input_ids = torch.tensor([p + c], device='cuda')
            with torch.autocast('cuda', dtype=torch.bfloat16):
                # Logits only at the positions that predict the rewrite (len(p)-1 .. end-1).
                logits = model(input_ids=input_ids, logits_to_keep=len(c) + 1).logits[0, :-1]
            logp = -torch.nn.functional.cross_entropy(logits.float(), torch.tensor(c, device='cuda'),
                                                      reduction='none')
            loss = -adv[i] * logp.mean() / len(samples)
            loss.backward()
            total_loss += loss.item()
            del logits, logp, loss
        norm = torch.nn.utils.clip_grad_norm_(trainable, GRPO['max_grad_norm']).item() if used else 0.0
        if used:
            optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        train_seconds = time.time() - t2

        kinds = Counter(outcome_kind(w) for _, w in scored)
        record = {'step': step, 'mean_reward': sum(rewards) / len(rewards), 'rewards': rewards,
                  'outcomes': dict(kinds), 'trained_sequences': len(used), 'loss': total_loss, 'grad_norm': norm,
                  'mean_completion_tokens': sum(len(s[0]) for s in samples) / len(samples),
                  'generate_seconds': round(gen_seconds, 1), 'reward_seconds': round(reward_seconds, 1),
                  'train_seconds': round(train_seconds, 1), 'elapsed_seconds': round(time.time() - started_all, 1),
                  'peak_gpu_gib': round(torch.cuda.max_memory_allocated() / 2**30, 1)}
        log.write(json.dumps(record) + '\n'); log.flush()
        for i, (comp, truncated, text) in enumerate(samples):
            completions.write(json.dumps({'step': step, 'task_id': items[i][0], 'reward': rewards[i],
                'outcome': scored[i][1][:200], 'advantage': adv[i], 'tokens': len(comp), 'truncated': truncated,
                'text': text}) + '\n')
        completions.flush()
        print('GRPO_STEP', json.dumps({k: v for k, v in record.items() if k != 'rewards'}), flush=True)
        if time.time() > deadline:
            print(f'Stopping at step {step}: train-hours budget reached', flush=True)
            break
    log.close(); completions.close()
    model.save_pretrained(out / 'adapter')
    receipt = {'model': common.MODEL, 'revision': common.REVISION, 'algorithm': 'GRPO (single-turn)',
               'penalty': args.penalty, 'reward_settings': {**BASE_REWARD, 'trivial_penalty': args.penalty,
               'same_plan_penalty': args.penalty, 'plan_fingerprint': 'alias-normalized'},
               'grpo': GRPO, 'optimizer_steps': step, 'max_steps': steps, 'stopped_by_budget': step < steps,
               'prompts_seen': step * PROMPTS_PER_STEP, 'tasks': Path(args.tasks).name,
               'tasks_sha256': common.sha256_file(args.tasks), 'timing_filter_skipped': skipped,
               'train_seconds': round(time.time() - started_all, 1), 'gpu': torch.cuda.get_device_name(0),
               'peak_gpu_bytes': torch.cuda.max_memory_allocated(),
               'adapter_sha256': common.sha256_file(out / 'adapter' / 'adapter_model.safetensors')}
    (out / 'training_receipt.json').write_text(json.dumps(receipt, indent=2))
    print('GRPO_DONE', json.dumps({k: receipt[k] for k in ('penalty', 'optimizer_steps', 'train_seconds')}), flush=True)
