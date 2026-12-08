"""Freeze every v7 golden original and its database for GRPO; never expose targets."""
import hashlib
import json
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
SPLIT = ROOT / 'benchmarks/splits/v7'


def query_set_indices(path, limit=None):
    """Query indices of a training subset file (JSONL rows with query_index), in file order."""
    indices = [json.loads(line)['query_index'] for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]
    if len(set(indices)) != len(indices):
        raise ValueError(f'{path}: duplicate query indices')
    return indices[:limit] if limit else indices


def load_tasks(indices=None):
    """Every v7 golden original, or only `indices` (a subset, returned in that order)."""
    from grpo_common import checksum, read_jsonl, digest, held_out_signatures, assert_no_held_out_overlap
    summary = json.loads((SPLIT / 'summary.json').read_text())
    for name in ('golden.jsonl', 'train.jsonl', 'test.jsonl', 'validation.jsonl', 'execution_tasks.jsonl'):
        if checksum(SPLIT / name) != summary['manifest_sha256'][name]:
            raise ValueError(f'v7 manifest mismatch: {name}')
    rows = read_jsonl(SPLIT / 'golden.jsonl')
    train = {r['query_index']: r for r in read_jsonl(SPLIT / 'train.jsonl')}
    for row in rows:
        assert row['query_index'] in train
        assert digest(row['sql']) == row['input_sha256'] == train[row['query_index']]['input_sha256']
    assert len(rows) == summary['golden_count']
    for name in ('test', 'validation'):
        assert_no_held_out_overlap(rows, held_out_signatures(read_jsonl(SPLIT / f'{name}.jsonl')), f'v7 {name}')
    if indices is not None:
        by_index = {r['query_index']: r for r in rows}
        missing = [i for i in indices if i not in by_index]
        if missing:
            raise ValueError(f'not v7 golden queries: {missing[:10]}')
        rows = [by_index[i] for i in indices]
    # Explicit whitelist: reference rewrites and manual review evidence never enter a prompt or reward.
    return [{k: r[k] for k in ('query_index', 'dataset', 'schema', 'query_id', 'sql', 'input_sha256')} for r in rows]


def prepare_one(payload_path):
    import duckdb
    from grpo_explain import analyze, bounded
    import execute_all_queries as runner
    payload = json.loads(Path(payload_path).read_text())
    row, spec, out = payload['row'], payload['spec'], Path(payload['out'])
    idx = str(row['query_index'])
    receipt = out / 'tasks' / f'{idx}.json'
    if spec['database'] != ':memory:':
        source = ROOT / 'benchmarks' / spec['database']
        database = out / 'databases' / Path(spec['database']).name
        database.parent.mkdir(exist_ok=True)
        if not database.exists():
            temporary = database.with_suffix('.part')
            shutil.copyfile(source, temporary); temporary.replace(database)
    else:
        directory = out / 'fixtures' / idx; directory.mkdir(parents=True, exist_ok=True)
        database = directory / 'fixture.duckdb'
        if database.exists():
            database.unlink()  # A receipt is the completion marker, never trust partial setup.
        con = duckdb.connect(str(database))
        try:
            con.execute("SET threads=2; SET memory_limit='12GB'")
            plan = spec['plan']
            if plan.get('error'):
                raise ValueError(plan['error'])
            for extension in plan['requires']:
                if extension in ('parquet', 'json', 'httpfs'):
                    continue  # Remote data is localized before execution.
                if not re.fullmatch(r'\w+', extension):
                    raise ValueError('Invalid extension name')
                con.execute(f'INSTALL {extension}; LOAD {extension}')
            notes = set()
            for sql in plan['loads']:
                sql = runner.localized(sql, directory, notes)
                sql = re.sub(r'(\bCALL\s+(?:dbgen|dsdgen)\s*\(\s*sf\s*=\s*)[^,)]+', r'\g<1>0.01', sql, flags=re.I)
                if re.search(r"(?:read_\w+\s*\(\s*|ATTACH\s*)'https?://", sql, re.I):
                    raise ValueError('Fixture has an unlocalized remote file')
                result = runner.execute_phase(con, sql, 1800, setup_notes=notes, phase_name='setup')
                if result['status'] != 'ok':
                    raise ValueError(result.get('error', result['status']))
            con.execute('CHECKPOINT')
        finally:
            con.close()
    item = {**row, 'database': str(database), 'explain_analyze': '',
            'verification_scope': 'exact results on the frozen golden benchmark fixture'}
    receipt.write_text(json.dumps(item) + '\n')


def prepare(out, commit=None, indices=None):
    rows = load_tasks(indices)
    specs = {r['query_index']: r for r in map(json.loads, (SPLIT / 'execution_tasks.jsonl').read_text().splitlines())}
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    ready, failures = [], []
    for n, row in enumerate(rows, 1):
        if commit is not None and n % 10 == 1:
            commit()
        idx = str(row['query_index']); spec = specs[row['query_index']]
        receipt = out / 'tasks' / f'{idx}.json'
        receipt.parent.mkdir(exist_ok=True)
        if receipt.exists():
            item = json.loads(receipt.read_text())
            assert item['input_sha256'] == row['input_sha256']
            ready.append(item); continue
        try:
            import subprocess, sys
            request = out / 'tasks' / f'{idx}.request.json'
            request.write_text(json.dumps({'row': row, 'spec': spec, 'out': str(out)}))
            failure = None
            for attempt in range(2):
                result = subprocess.run([sys.executable, __file__, '--task', str(request)],
                    capture_output=True, text=True, timeout=2400)
                if result.returncode == 0 and receipt.exists():
                    failure = None
                    break
                failure = f'worker exit {result.returncode}: {result.stderr[-1500:]}'
            if failure:
                raise RuntimeError(failure)
            request.unlink(missing_ok=True)
            item = json.loads(receipt.read_text())
            ready.append(item)
            print(f'GOLDEN_PREP {n}/{len(rows)} query={idx} ready', flush=True)
        except Exception as error:
            failures.append({'query_index': row['query_index'], 'error': f'{type(error).__name__}: {error}'})
            print(f'GOLDEN_PREP_ERROR {idx}: {error}', flush=True)
    (out / 'preparation_failures.json').write_text(json.dumps(failures, indent=2) + '\n')
    if failures:
        raise RuntimeError(f'{len(failures)} golden queries failed preparation; no queries silently excluded')
    manifest = out / 'golden_tasks.jsonl'
    manifest.write_text(''.join(json.dumps(r) + '\n' for r in ready))
    (out / 'preparation.json').write_text(json.dumps({'queries': len(ready),
        'golden_sha256': hashlib.sha256((SPLIT / 'golden.jsonl').read_bytes()).hexdigest(),
        'tasks_sha256': hashlib.sha256(manifest.read_bytes()).hexdigest()}, indent=2) + '\n')
    return len(ready)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', help='prepare one task (internal: run in a subprocess by prepare)')
    parser.add_argument('--prepare', type=Path, help='prepare every golden task, or --query-set, into this folder')
    parser.add_argument('--query-set', type=Path)
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.task:
        prepare_one(args.task)
    elif args.prepare:
        indices = query_set_indices(args.query_set, args.limit) if args.query_set else None
        print('GOLDEN_PREP_DONE', prepare(args.prepare, indices=indices), flush=True)
    else:
        parser.error('give --prepare or --task')
