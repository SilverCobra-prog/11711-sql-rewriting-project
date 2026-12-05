# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Helpers for manual rewrite passes: candidates, status, show, skip.

    uv run scripts/manual_pass_queue.py candidates --queue <dir>   # write <dir>/todo.txt
    uv run scripts/manual_pass_queue.py batch slow_over_5s --queue <dir>  # todo.txt from a named batch
    uv run scripts/manual_pass_queue.py status --queue <dir>       # counts + ready-to-write list
    uv run scripts/manual_pass_queue.py show 3671 2764             # SQL, database, schema, fixture
    uv run scripts/manual_pass_queue.py skip 3535 "already pre-aggregated; ranking needs all users"

State lives in benchmarks/manual_passes/ (attempts.jsonl, precheck.jsonl,
skipped.jsonl) so teammates continue the same journal. See benchmarks/MANUAL_PASSES.md.
"""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from benchmark_duckdb import BASE  # noqa: E402

STATE = BASE / 'manual_passes'
SPLIT = BASE / 'splits/v6'
NONDETERMINISTIC_SQL = re.compile(r'CURRENT_|NOW\(\)|RANDOM\(|TODAY\(|UUID\(|GEN_RANDOM')
UNORDERED_STRING_AGG = re.compile(r'(STRING_AGG|ARRAY_AGG|GROUP_CONCAT|LISTAGG)\s*\((?![^)]*ORDER BY)')


def read_jsonl(path):
    path = Path(path)
    return [json.loads(l) for l in path.read_text(encoding='utf-8').splitlines() if l.strip()] if path.exists() else []


def silver_rows(split):
    return {r['query_index']: r for r in read_jsonl(split / 'silver.jsonl')}


def handled(state):
    attempted = {a['query_index'] for a in read_jsonl(state / 'attempts.jsonl')}
    pre = {}
    for r in read_jsonl(state / 'precheck.jsonl'):
        pre[r['query_index']] = r['verdict']
    skipped = {r['query_index']: r['reason'] for r in read_jsonl(state / 'skipped.jsonl')}
    return attempted, pre, skipped


def candidates(args):
    """Prioritized precheck list: plausible, not yet prechecked, attempted or skipped."""
    csv.field_size_limit(2**31 - 1)
    with (BASE / 'execution_profiled_fair.csv').open(newline='', encoding='utf-8') as stream:
        base = {int(r['query_index']): r for r in csv.DictReader(stream)}
    rows = silver_rows(args.split)
    attempted, pre, skipped = handled(args.state)
    tiers = {}
    for i, r in rows.items():
        b = base.get(i)
        if i in pre or i in attempted or i in skipped or not b or b['status'] != 'ok' or b['rows_returned'] in ('', '0'):
            continue
        ms = float(b['execution_ms'])
        if not (args.min_ms <= ms <= args.max_ms) or int(b['rows_returned']) > args.max_rows:
            continue
        u = r['sql'].upper()
        if NONDETERMINISTIC_SQL.search(u) or UNORDERED_STRING_AGG.search(u):
            continue
        joins, grouped = len(re.findall(r'\bJOIN\b', u)), 'GROUP BY' in u
        db = (b['database'] or ':memory:').split('/')[-1]
        tier = (1 if 'stackoverflow' in db and joins >= 2 and grouped else
                2 if 'job' in db and joins >= 2 and grouped else
                3 if joins >= 2 and grouped else 4)
        tiers.setdefault(tier, []).append((-ms, i))
    order = [i for t in sorted(tiers) for _, i in sorted(tiers[t])]
    args.queue.mkdir(parents=True, exist_ok=True)
    (args.queue / 'todo.txt').write_text(''.join(f'{i}\n' for i in order))
    print({f'tier {t}': len(v) for t, v in sorted(tiers.items())}, 'total', len(order), '->', args.queue / 'todo.txt')


def batch(args):
    """Write <queue>/todo.txt from benchmarks/manual_passes/batches/<name>.jsonl, minus handled queries."""
    path = args.state / 'batches' / f'{args.name}.jsonl'
    if not path.exists():
        names = sorted(p.stem for p in (args.state / 'batches').glob('*.jsonl'))
        raise SystemExit(f'No batch {args.name!r}; available: {names}')
    rows = silver_rows(args.split)
    attempted, pre, skipped = handled(args.state)
    entries = read_jsonl(path)
    todo = [e['query_index'] for e in entries if e['query_index'] in rows
            and e['query_index'] not in pre and e['query_index'] not in attempted and e['query_index'] not in skipped]
    ready = [e['query_index'] for e in entries if pre.get(e['query_index']) == 'ok'
             and e['query_index'] not in attempted and e['query_index'] not in skipped]
    args.queue.mkdir(parents=True, exist_ok=True)
    (args.queue / 'todo.txt').write_text(''.join(f'{i}' + chr(10) for i in todo))
    print(f'batch {args.name}: {len(entries)} queries; {len(todo)} still need a precheck -> '
          f'{args.queue / "todo.txt"}; {len(ready)} prechecked and ready to write')


def status(args):
    rows = silver_rows(args.split)
    attempted, pre, skipped = handled(args.state)
    queued = {int(p.stem) for p in args.queue.glob('*.sql') if p.stem.isdigit()} if args.queue else set()
    ok = [i for i, v in pre.items() if v == 'ok' and i in rows]
    ready = [i for i in ok if i not in attempted and i not in queued and i not in skipped]
    backlog = len([l for l in (args.queue / 'todo.txt').read_text().splitlines() if l.strip()]) \
        if args.queue and (args.queue / 'todo.txt').exists() else 0
    verdicts = {}
    for v in pre.values():
        verdicts[v] = verdicts.get(v, 0) + 1
    print(f'prechecked {len(pre)} {verdicts}; attempted {len(attempted)}; queued {len(queued)}; '
          f'skipped {len(skipped)}; precheck backlog {backlog}')
    print('ready to write:', ' '.join(map(str, ready)))


def show(args):
    sys.stdout.reconfigure(encoding='utf-8')
    rows = silver_rows(args.split)
    tasks = {r['query_index']: r for r in read_jsonl(args.split / 'execution_tasks.jsonl')}
    history = {}
    for a in read_jsonl(args.state / 'attempts.jsonl'):
        history.setdefault(a['query_index'], []).append(a)
    for i in args.indices:
        r, t = rows.get(i), tasks.get(i)
        if r is None:
            print(f'===== {i}: not in silver'); continue
        print(f'===== {i} {r["dataset"]} {r["query_id"]} database={t["database"]}')
        for a in history.get(i, []):
            m = a.get('measurement') or {}
            print(f'-- earlier try {a["pass_number"]}: {m.get("status")} {m.get("paired_speedup", "")}')
        if t.get('plan') and t['plan'].get('loads'):
            print('-- fixture setup:'); print('\n'.join(x[:args.fixture_chars] for x in t['plan']['loads']))
        print(r['sql'].strip())


def skip(args):
    args.state.mkdir(parents=True, exist_ok=True)
    with (args.state / 'skipped.jsonl').open('a', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps({'query_index': args.index, 'reason': args.reason,
                            'author': args.author, 'skipped_utc': datetime.now(timezone.utc).isoformat()}) + '\n')
    print(f'skipped {args.index}')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--split', type=Path, default=SPLIT)
    parser.add_argument('--state', type=Path, default=STATE)
    sub = parser.add_subparsers(dest='command', required=True)
    c = sub.add_parser('candidates'); c.add_argument('--queue', type=Path, required=True)
    c.add_argument('--min-ms', type=float, default=30); c.add_argument('--max-ms', type=float, default=5000)
    c.add_argument('--max-rows', type=int, default=20000); c.set_defaults(func=candidates)
    bt = sub.add_parser('batch'); bt.add_argument('name'); bt.add_argument('--queue', type=Path, required=True)
    bt.set_defaults(func=batch)
    s = sub.add_parser('status'); s.add_argument('--queue', type=Path); s.set_defaults(func=status)
    sh = sub.add_parser('show'); sh.add_argument('indices', type=int, nargs='+')
    sh.add_argument('--fixture-chars', type=int, default=600); sh.set_defaults(func=show)
    k = sub.add_parser('skip'); k.add_argument('index', type=int); k.add_argument('reason')
    k.add_argument('--author', default='claude-code-manual'); k.set_defaults(func=skip)
    args = parser.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
