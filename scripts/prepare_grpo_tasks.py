# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3", "tokenizers"]
# ///
"""Freeze the GRPO training pool: training-split SQLStorm queries on the TPC-H/TPC-DS schemas.

Run from the repository root:  uv run scripts/prepare_grpo_tasks.py
Uses only the training split; validation and test rows are read solely to prove
disjointness. No model is called and nothing is uploaded.
"""
from collections import Counter
import csv
from datetime import datetime, timezone
import json
import threading
import time
import urllib.request

import duckdb

from grpo_common import (BASE, MAX_COMPLETION_TOKENS, MAX_SQL_TOKENS, MODEL, REVISION,
    SPLIT_SEED, TASK_MANIFEST, TASKS, TRAIN_SCHEMAS, assert_no_held_out_overlap, checksum, digest,
    held_out_signatures, instruction, prompt_content, read_jsonl, train_order_key)

SPLIT = BASE / 'splits/v1'
DEV_DBS = {'tpch': BASE / 'tpch/data/tpch-sf0.01.duckdb', 'tpcds': BASE / 'tpcds/data/tpcds-sf0.01.duckdb'}
TIMEOUT_S = 30.0
SLOW_S = 1.0


def tokenizer():
    from tokenizers import Tokenizer
    cache = BASE / 'results/grpo-tokenizer' / REVISION / 'tokenizer.json'
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        url = f'https://huggingface.co/{MODEL}/resolve/{REVISION}/tokenizer.json'
        with urllib.request.urlopen(url, timeout=60) as source:
            cache.write_bytes(source.read())
    return Tokenizer.from_file(str(cache)), checksum(cache)


def _norm(value):
    return float(f'{value:.6g}') if isinstance(value, float) else value   # as duckrl.env.compare


def run(con, sql):
    """Result multiset (floats rounded like the reward's comparison) and seconds."""
    cur = con.cursor()
    timer = threading.Timer(TIMEOUT_S, cur.interrupt); timer.start()
    try:
        start = time.perf_counter(); rows = cur.execute(sql).fetchall()
        return Counter(repr(tuple(map(_norm, r))) for r in rows), time.perf_counter() - start
    finally:
        timer.cancel()


def single_select(con, sql):
    ast = json.loads(con.execute('SELECT json_serialize_sql(?)', [sql]).fetchone()[0])
    return not ast.get('error') and len(ast['statements']) == 1


def main():
    import sys
    if TASKS.exists() and '--refreeze' not in sys.argv:
        sys.exit(f'{TASKS} is already frozen; pass --refreeze only if nothing has trained on it yet')
    summary = json.loads((SPLIT / 'summary.json').read_text())
    for name in ('train.jsonl', 'validation.jsonl', 'test.jsonl'):
        if checksum(SPLIT / name) != summary['manifest_sha256'][name]:
            raise ValueError('Frozen split changed: ' + name)
    train = read_jsonl(SPLIT / 'train.jsonl')
    held = read_jsonl(SPLIT / 'validation.jsonl') + read_jsonl(SPLIT / 'test.jsonl')
    held_keys = {k: {r[k] for r in held} for k in ('query_index', 'input_sha256', 'leakage_group')}
    tok, tokenizer_sha = tokenizer()
    cons = {s: duckdb.connect(str(p), read_only=True) for s, p in DEV_DBS.items()}
    reasons = Counter(); kept = []; groups = set()
    candidates = sorted((r for r in train if r['dataset'] == 'sqlstorm' and r['schema'] in TRAIN_SCHEMAS),
                        key=lambda r: train_order_key(r['query_index']))
    for row in candidates:
        if row['split'] != 'train' or any(row[k] in held_keys[k] for k in held_keys):
            raise ValueError('Training row overlaps validation/test: %s' % row['query_index'])
        if digest(row['sql']) != row['input_sha256']:
            raise ValueError('Training SQL checksum differs: %s' % row['query_index'])
        con = cons[row['schema']]
        sql_tokens = len(tok.encode(row['sql'], add_special_tokens=False).ids)
        if row['leakage_group'] in groups:
            reasons['same_family_as_earlier_task'] += 1; continue
        if sql_tokens > MAX_SQL_TOKENS:
            reasons['sql_over_token_budget'] += 1; continue
        try:
            if not single_select(con, row['sql']):
                reasons['not_single_select'] += 1; continue
            (first, s1), (second, s2), (third, s3) = (run(con, row['sql']) for _ in range(3))
        except duckdb.InterruptException:
            reasons['dev_timeout'] += 1; continue
        except duckdb.Error:
            reasons['dev_error'] += 1; continue
        n = sum(first.values())
        if n == 0:
            # Any empty query "matches" an empty original; such tasks reward degenerate rewrites.
            reasons['empty_result_on_dev'] += 1; continue
        if not first == second == third:
            # e.g. LIMIT without a total ORDER BY: equivalence rewards would be coin flips.
            reasons['nondeterministic_result'] += 1; continue
        if max(s1, s2, s3) > SLOW_S:
            # Far below the timeout, so machine speed cannot flip a query in or out.
            reasons['dev_slower_than_%gs' % SLOW_S] += 1; continue
        groups.add(row['leakage_group'])
        kept.append({k: row[k] for k in ('query_index', 'dataset', 'query_id', 'schema', 'source_path',
                                         'source_sha256', 'input_sha256', 'leakage_group', 'sql')} |
                    {'dev_rows': n, 'sql_tokens': sql_tokens,
                     'prompt_tokens': len(tok.encode(prompt_content(row['sql']), add_special_tokens=False).ids)})
    # Independent of stored labels: recompute signatures of every held-out input, including
    # the exact inputs of the published zero-shot (and three-shot, if present) runs.
    checks = [assert_no_held_out_overlap(kept, held_out_signatures(held), 'validation.jsonl + test.jsonl')]
    csv.field_size_limit(2**31 - 1)
    for name in ('qwen35_9b_colab_nf4_zero_shot.csv', 'qwen35_9b_colab_three_shot_rewrites.csv'):
        if (BASE / name).exists():
            with (BASE / name).open(newline='', encoding='utf-8') as source:
                checks.append(assert_no_held_out_overlap(kept, held_out_signatures(csv.DictReader(source)), name))
    TASKS.parent.mkdir(parents=True, exist_ok=True)
    TASKS.write_text(''.join(json.dumps(r) + '\n' for r in kept), encoding='utf-8', newline='\n')
    manifest = {
        'created_utc': datetime.now(timezone.utc).isoformat(), 'duckdb_version': duckdb.__version__,
        'source': 'benchmarks/splits/v1/train.jsonl', 'train_manifest_sha256': checksum(SPLIT / 'train.jsonl'),
        'schemas': list(TRAIN_SCHEMAS), 'candidates': len(candidates), 'tasks': len(kept),
        'tasks_by_schema': dict(Counter(r['schema'] for r in kept)), 'excluded': dict(reasons),
        'order': f'sha256("{SPLIT_SEED}:" + query_index), ascending; first task per leakage family kept',
        'criteria': {'single_select': True, 'nonempty_on_sf0.01_dev': True, 'dev_timeout_seconds': TIMEOUT_S, 'max_dev_seconds': SLOW_S, 'identical_result_on_three_runs': True,
                     'max_sql_tokens': MAX_SQL_TOKENS, 'max_completion_tokens': MAX_COMPLETION_TOKENS},
        'dev_databases': {s: {'path': str(p.relative_to(BASE).as_posix()), 'sha256': checksum(p)} for s, p in DEV_DBS.items()},
        'tokenizer': {'model': MODEL, 'revision': REVISION, 'sha256': tokenizer_sha},
        'instruction_sha256': digest(instruction()),
        'disjoint_from': ['validation.jsonl', 'test.jsonl'], 'disjoint_by': list(held_keys),
        'held_out_checks': checks,
        'tasks_sha256': checksum(TASKS),
        'note': 'Selection uses no model output, rewrite, timing threshold or test information. '
                'Colab drops tasks whose original fails or exceeds the timing limit on the SF 0.1 timing database.'}
    TASK_MANIFEST.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8', newline='\n')
    print(json.dumps({k: manifest[k] for k in ('candidates', 'tasks', 'tasks_by_schema', 'excluded')}, indent=2))


if __name__ == '__main__':
    main()
