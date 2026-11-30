# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3", "tokenizers"]
# ///
"""Freeze a balanced 40-train/32-validation diagnostic set; never select from test."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import threading
import time
import statistics

import duckdb
from tokenizers import Tokenizer

from grpo_common import BASE, ROOT, MODEL, REVISION, checksum, read_jsonl, digest, held_out_signatures, assert_no_held_out_overlap
from grpo_small_common import VERSION, ARMS, EVALUATIONS, sha, save
sys.path.insert(0, str(ROOT / 'duckrl'))
from duckrl import db, env


def run(con, sql, seconds=10):
    timer = threading.Timer(seconds, con.interrupt); timer.daemon = True; timer.start()
    try:
        start = time.perf_counter(); result = con.execute(sql)
        schema = [(c[0], str(c[1])) for c in result.description]
        rows = result.fetchmany(10001)
        if len(rows) > 10000:
            raise ValueError('too_many_rows')
        return (schema, Counter(repr(tuple(env._norm(v) for v in row)) for row in rows)), len(rows), time.perf_counter() - start
    finally:
        timer.cancel(); timer.join()


def select(rows, count_each, cons, timing, tokenizer, source):
    selected = {'tpch': [], 'tpcds': []}; rejected = Counter()
    ordered = sorted(rows, key=lambda r: sha(VERSION + ':' + source + ':' + str(r['query_index'])))
    for row in ordered:
        schema = row.get('schema')
        if schema not in selected or len(selected[schema]) == count_each or row.get('dataset') != 'sqlstorm':
            continue
        if row.get('split') not in (None, source):raise ValueError('Source split label differs')
        sql = row['sql']
        if digest(sql) != row['input_sha256']:
            raise ValueError('Source SQL checksum changed')
        tokens = len(tokenizer.encode(sql, add_special_tokens=False).ids)
        if tokens > 700:
            rejected['too_many_sql_tokens'] += 1; continue
        try:
            cur = cons[schema]
            statements = cur.extract_statements(sql)
            if len(statements) != 1 or str(statements[0].type) != 'StatementType.SELECT':
                rejected['not_single_select'] += 1; continue
            a, n, ta = run(cur, sql)
            b, _, tb = run(cur, sql)
            c, _, tc = run(cur, sql)
            if not n or a != b or a != c or max(ta, tb, tc) > 1:
                rejected['empty_unstable_or_slow_dev'] += 1; continue
            samples = [run(timing[schema], sql)[2] for _ in range(3)]
            tt = statistics.median(samples)
            if source == 'train' and not .05 <= tt <= 1.0:
                rejected['outside_training_timing_band'] += 1; continue
        except Exception as error:
            rejected[type(error).__name__] += 1; continue
        selected[schema].append({**row, 'split': source, 'dev_rows': n, 'sql_tokens': tokens, 'selection_timing_seconds': tt})
        print(source, schema, len(selected[schema]), '/', count_each, row['query_index'], flush=True)
        if all(len(v) == count_each for v in selected.values()): break
    if any(len(v) != count_each for v in selected.values()):
        raise ValueError('Not enough stable eligible queries: ' + str({k: len(v) for k,v in selected.items()}))
    # Prefixes are balanced too: five updates use the first 20, ten use all 40.
    return [r for pair in zip(selected['tpch'], selected['tpcds']) for r in pair], dict(rejected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=BASE / 'grpo/small-v1')
    args = parser.parse_args(); output = args.output.resolve()
    if (output / 'manifest.json').exists():
        raise ValueError('Pilot is frozen already; do not silently resample')
    summary = json.loads((BASE / 'splits/v1/summary.json').read_text())
    for name in ['train.jsonl', 'validation.jsonl', 'test.jsonl']:
        if checksum(BASE / 'splits/v1' / name) != summary['manifest_sha256'][name]:
            raise ValueError('Dataset split changed')
    tasks = read_jsonl(BASE / 'grpo/v1/train_tasks.jsonl')
    validation = read_jsonl(BASE / 'splits/v1/validation.jsonl')
    test = read_jsonl(BASE / 'splits/v1/test.jsonl')
    tokenizer_path = BASE / 'results/qwen35-9b-zero-shot-test-v1/tokenizer.json'
    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    dev_paths = {kind: BASE / f'{kind}/data/{kind}-sf0.01.duckdb' for kind in ['tpch','tpcds']}
    timing_paths = {}
    for kind in dev_paths:
        paths = db.build_tpc(str(BASE / 'results/grpo-small-v1-cpu-dbs' / kind), kind,
                             specs={'timing': (.1, None, None), 'dev': (.01, None, None)})
        timing_paths[kind] = paths['timing']
    cons = {k: duckdb.connect(str(v), read_only=True) for k,v in dev_paths.items()}
    timing = {k: duckdb.connect(str(v), read_only=True) for k,v in timing_paths.items()}
    for con in [*cons.values(), *timing.values()]:
        con.execute("SET threads=2; SET memory_limit='4GB'")
    train, tr_rejected = select(tasks, 20, cons, timing, tokenizer, 'train')
    val, va_rejected = select(validation, 16, cons, timing, tokenizer, 'validation')
    assert_no_held_out_overlap(train, held_out_signatures(validation + test), 'all validation + test')
    assert_no_held_out_overlap(val, held_out_signatures(read_jsonl(BASE / 'splits/v1/train.jsonl') + test), 'all train + test')
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in [('train.jsonl', train), ('validation.jsonl', val)]:
        (output / name).write_text(''.join(json.dumps(r) + '\n' for r in rows))
    # The core loader's minimal manifest keeps the same provenance checks.
    save(output / 'train_manifest.json', {'tasks': len(train), 'tasks_sha256': checksum(output / 'train.jsonl')})
    save(output / 'manifest.json', {'version': VERSION, 'model': MODEL, 'revision': REVISION,
        'train_queries': 40, 'validation_queries': 32, 'headroom_train_indices': [r['query_index'] for r in train[:16]],
        'arms': ARMS, 'evaluations': EVALUATIONS, 'selection_seed': VERSION,
        'source_split_sha256': summary['manifest_sha256'], 'train_rejections': tr_rejected, 'validation_rejections': va_rejected,
        'tokenizer_sha256': checksum(tokenizer_path), 'files': {n: checksum(output/n) for n in ['train.jsonl','train_manifest.json','validation.jsonl']},
        'selection': 'Original SQL only; nonempty stable dev results, <=10000 rows, <=700 SQL tokens, <=1s dev; training median-of-three timing between 50ms and 1s; validation timing <=10s; balanced schemas and prefixes',
        'test_use': 'Disjointness signatures only; no generation, training, reward or tuning',
        'max_gpu_hours': 4, 'max_compute_units': 40,
        'scope': 'Single-seed small diagnostic. Validation subset only; not the 1121-case test benchmark.'})
    print(json.dumps({'train': len(train), 'validation': len(val), 'output': str(output)}), flush=True)


if __name__ == '__main__': main()
