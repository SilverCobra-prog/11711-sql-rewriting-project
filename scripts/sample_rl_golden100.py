"""Sample 100 training queries for the GRPO reward-penalty sweep (split v8 golden).

Draws from the 740 v8 golden queries: the training queries with a verified rewrite above
1.1x in two timing rounds. The 35 ID-test queries are not golden in v8, and validation/test
never are. DuckDB fixtures that read external files (parquet/CSV downloads, ${BENCHMARK_DIR})
are left out, since a Colab VM does not have them. The sample is stratified by database,
proportional to the eligible pool, with a fixed seed. Rows are written in a shuffled order,
which is the training order, so each four-prompt GRPO update mixes schemas.

Each row keeps only what a prompt may contain (no reference rewrite or speedups):
query_index, dataset, schema, query_id, database, input_sha256, sql.

    python scripts/sample_rl_golden100.py
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import re

ROOT = Path(__file__).resolve().parents[1]
SPLIT = ROOT / 'benchmarks/splits/v8'
DEFAULT_OUT = ROOT / 'benchmarks/rl/v8_golden100_seed11711.jsonl'


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def needs_external_files(spec):
    loads = ' '.join((spec.get('plan') or {}).get('loads', []))
    return bool(re.search(r"'[^']*\.(?:parquet|csv|json|tbl|gz)[^']*'", loads)) or bool((spec.get('plan') or {}).get('error'))


def sample(size, seed):
    golden = read_jsonl(SPLIT / 'golden.jsonl')
    specs = {r['query_index']: r for r in read_jsonl(SPLIT / 'execution_tasks.jsonl')}
    held_out = {r['query_index'] for name in ('validation', 'ood_test', 'id_test') for r in read_jsonl(SPLIT / f'{name}.jsonl')}
    pool = [r for r in golden if r['query_index'] not in held_out
            and not (specs[r['query_index']]['database'] == ':memory:' and needs_external_files(specs[r['query_index']]))]
    strata = {}
    for row in sorted(pool, key=lambda r: r['query_index']):
        strata.setdefault(specs[row['query_index']]['database'], []).append(row)
    # Largest-remainder apportionment of `size` across databases, proportional to the pool.
    quotas = {db: size * len(rows) / len(pool) for db, rows in strata.items()}
    counts = {db: int(q) for db, q in quotas.items()}
    for db in sorted(quotas, key=lambda d: (-(quotas[d] - counts[d]), d))[:size - sum(counts.values())]:
        counts[db] += 1
    rng = random.Random(seed)
    chosen = [row for db in sorted(strata) for row in rng.sample(strata[db], counts[db])]
    rng.shuffle(chosen)
    rows = [{'query_index': r['query_index'], 'dataset': r['dataset'], 'schema': r['schema'], 'query_id': r['query_id'],
             'database': specs[r['query_index']]['database'], 'input_sha256': r['input_sha256'], 'sql': r['sql']}
            for r in chosen]
    for row in rows:
        if hashlib.sha256(row['sql'].encode()).hexdigest() != row['input_sha256']:
            raise ValueError(f'{row["query_index"]}: SQL does not match input_sha256')
    return rows, len(pool), counts


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--size', type=int, default=100)
    parser.add_argument('--seed', type=int, default=11711)
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    rows, pool_size, counts = sample(args.size, args.seed)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8', newline='\n')
    print(json.dumps({'out': args.out.relative_to(ROOT).as_posix(), 'queries': len(rows), 'eligible_pool': pool_size,
                      'by_database': counts, 'by_dataset': dict(Counter(r['dataset'] for r in rows))}, indent=2))


if __name__ == '__main__':
    main()
