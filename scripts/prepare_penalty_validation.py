"""Freeze only original SQL, validation fixtures, and original EXPLAIN ANALYZE."""
from collections import Counter
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'benchmarks/results/reward-penalty-validation-v8'
PREP = OUT / 'prepared'
FIELDS = ('query_index', 'dataset', 'schema', 'query_id', 'sql', 'input_sha256')


def profile(request_path):
    import duckdb
    from grpo_explain import analyze, bounded
    r = json.loads(Path(request_path).read_text())
    with duckdb.connect(r['database'], read_only=True, config={'threads': 2, 'memory_limit': '12GB'}) as con:
        text = bounded(analyze(con, r['sql'], 60))
    Path(r['output']).write_text(text)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--profile':
        return profile(sys.argv[2])
    from grpo_common import checksum, assert_no_held_out_overlap, held_out_signatures
    split = ROOT / 'benchmarks/splits/v8'
    summary = json.loads((split / 'summary.json').read_text())
    for name in ('validation.jsonl', 'execution_tasks.jsonl'):
        if checksum(split / name) != summary['manifest_sha256'][name]:
            raise ValueError('Validation manifest changed')
    rows = [{k: row[k] for k in FIELDS} for row in map(json.loads, (split / 'validation.jsonl').read_text().splitlines())]
    if len(rows) != 100 or len({row['query_index'] for row in rows}) != 100:
        raise ValueError('Expected the frozen 100-query validation set')
    train = [json.loads(line) for line in (ROOT / 'benchmarks/experiments/reward-penalty-pilot-20261208/train.jsonl').read_text().splitlines()]
    assert_no_held_out_overlap(train, held_out_signatures(rows), 'pilot validation')
    tasks = {r['query_index']: r for r in map(json.loads, (split / 'execution_tasks.jsonl').read_text().splitlines())}
    (PREP / 'tasks').mkdir(parents=True, exist_ok=True)
    (PREP / 'profiles').mkdir(exist_ok=True)
    (PREP / 'databases').mkdir(exist_ok=True)
    ready, failures = [], []
    for n, row in enumerate(rows, 1):
        index = row['query_index']
        receipt = PREP / 'tasks' / f'{index}.json'
        request = receipt.with_suffix('.request.json')
        spec = json.loads(json.dumps(tasks[index]))
        if spec.get('plan'):
            spec['plan']['loads'] = [re.sub(r'(?i)\bCREATE\s+TEMP(?:ORARY)?\s+(TABLE|VIEW)\b', r'CREATE \1', sql) for sql in spec['plan']['loads']]
        request.write_text(json.dumps(dict(row=row, spec=spec, out=str(PREP))))
        try:
            if not receipt.exists():
                subprocess.run([sys.executable, str(ROOT / 'scripts/grpo_golden.py'), '--task', str(request)], check=True, timeout=2400)
            item = json.loads(receipt.read_text())
            if item['input_sha256'] != row['input_sha256']:
                raise ValueError('Prepared SQL checksum mismatch')
            if spec['database'] == ':memory:':
                import duckdb
                with duckdb.connect(item['database']) as con:
                    views = con.execute("SELECT schema_name, view_name FROM duckdb_views() WHERE NOT internal").fetchall()
                    staged = []
                    quote = lambda s: '"' + s.replace('"', '""') + '"'
                    for i, (schema, name) in enumerate(views):
                        temp = '__validation_materialized_' + str(i)
                        con.execute(f'CREATE TABLE {quote(schema)}.{quote(temp)} AS SELECT * FROM {quote(schema)}.{quote(name)}')
                        staged.append((schema, name, temp))
                    for schema, name, temp in staged:
                        con.execute(f'DROP VIEW {quote(schema)}.{quote(name)}')
                    for schema, name, temp in staged:
                        con.execute(f'ALTER TABLE {quote(schema)}.{quote(temp)} RENAME TO {quote(name)}')
                    con.execute('CHECKPOINT')
            analysis = PREP / 'profiles' / f'{index}.txt'
            if not analysis.exists():
                p = analysis.with_suffix('.request.json')
                p.write_text(json.dumps(dict(database=item['database'], sql=row['sql'], output=str(analysis))))
                subprocess.run([sys.executable, __file__, '--profile', str(p)], check=True, timeout=75)
            if not analysis.read_text().strip():
                raise ValueError('Empty original profile')
            local = Path(item['database'])
            relative = local.relative_to(PREP)
            ready.append({**row, 'database': '/validation/' + relative.as_posix(),
                          'local_database': str(local), 'explain_analyze': analysis.read_text()})
            print(f'VALIDATION_PREP {n}/100 query={index}', flush=True)
        except Exception as error:
            failures.append(dict(query_index=index, error=str(error)))
            print(f'VALIDATION_PREP_FAILED {index}: {error}', flush=True)
        (OUT / 'preparation_status.json').write_text(json.dumps(dict(ready=len(ready), total=100, failures=failures), indent=2))
    if failures:
        raise RuntimeError('Validation preparation failed; no validation queries silently removed')
    path = PREP / 'validation_tasks.jsonl'
    path.write_text(''.join(json.dumps(r) + '\n' for r in ready))
    (PREP / 'manifest.json').write_text(json.dumps(dict(queries=100,
        validation_sha256=checksum(split / 'validation.jsonl'), tasks_sha256=checksum(path),
        source_counts=dict(Counter(r['dataset'] for r in ready))), indent=2))
    print('VALIDATION_PREPARATION_COMPLETE', flush=True)


if __name__ == '__main__':
    main()
