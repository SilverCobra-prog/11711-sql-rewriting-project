# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Measure one hand-written rewrite of a v6 silver query and journal it.

Uses the shared harness (manual_pass_harness.py): exact result equivalence on the
benchmark fixture, then two paired timing rounds in fresh worker processes. Before
a query's first try, the original is compared with itself (cached in
precheck.jsonl); a nondeterministic or empty-result original is reported and no
try is used. At most --max-tries attempts are allowed per query; every attempt is
appended to <output>/attempts.jsonl. merge_manual_promotions.py moves qualified
queries from silver to golden. See benchmarks/MANUAL_PASSES.md.

    uv run scripts/record_manual_rewrite.py --index 1234 --sql-file rewrite.sql \
        --reasoning "Why this is equivalent and faster"
"""
import argparse
import json
from pathlib import Path
import sys
import types

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manual_pass_harness as cmp  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--index', type=int, required=True)
    parser.add_argument('--sql-file', type=Path, required=True)
    parser.add_argument('--reasoning', required=True)
    parser.add_argument('--author', default='claude-code-manual', help='Recorded as the attempt author')
    parser.add_argument('--split', type=Path, default=cmp.BASE / 'splits/v6')
    parser.add_argument('--output', type=Path, default=cmp.BASE / 'manual_passes',
                        help='Shared, version-controlled journal directory')
    parser.add_argument('--max-tries', type=int, default=3, help='Attempts allowed per query')
    parser.add_argument('--threshold', type=float, default=1.1)
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--threads', type=int)
    parser.add_argument('--equivalence-timeout', type=int, default=300)
    parser.add_argument('--timing-timeout', type=int, default=300)
    parser.add_argument('--setup-timeout', type=int, default=120)
    parser.add_argument('--allow-empty-results', action='store_true')
    parser.add_argument('--memory-limit', default='12GB',
                        help="DuckDB memory limit per query (default 12GB; 'none' for unlimited)")
    args = parser.parse_args()
    if str(args.memory_limit).lower() == 'none':
        args.memory_limit = None
    print(record(args, args.index, args.sql_file.read_text(encoding='utf-8'), args.reasoning))


def record(args, index, candidate, reasoning):
    """Measure one rewrite and journal it; return a one-line summary."""
    args.index, args.reasoning = index, reasoning
    row = next((r for r in cmp.read_jsonl(args.split / 'silver.jsonl') if r['query_index'] == args.index), None)
    if row is None:
        return f'[{args.index}] not in {args.split}/silver.jsonl'
    tasks = {r['query_index']: r for r in cmp.read_jsonl(args.split / 'execution_tasks.jsonl')}
    row, task, original_sql = cmp.load_job(row, tasks)

    args.output.mkdir(parents=True, exist_ok=True)
    journal = cmp.Journal(args.output / 'attempts.jsonl')
    history = journal.histories.get(args.index, [])
    if any(cmp.qualified(a.get('measurement')) for a in history):
        return f'[{args.index}] already has a qualified rewrite; not measuring again'
    if len(history) >= args.max_tries:
        return f'[{args.index}] already used {len(history)} of {args.max_tries} tries; it stays silver'

    bench = cmp.Bench(args)
    if not history:
        # Original vs itself, cached; a failure here does not use up a try.
        verdict = cmp.Precheck(args.output / 'precheck.jsonl').check(row, task, original_sql, bench)
        if verdict['verdict'] != 'ok':
            return (f'[{args.index}] precheck: original is {verdict["verdict"]} ({verdict["detail"]}); '
                    'no rewrite can qualify, no try used')

    started = cmp.utc_now()
    review = {'decision': 'candidate', 'reasoning': args.reasoning, 'candidate_sql': candidate}
    measurement = bench.measure(task, original_sql, candidate)
    measurement['review_sha256'] = cmp.sha256(json.dumps(review, sort_keys=True))
    entry = {'query_index': args.index, 'dataset': row['dataset'], 'query_id': row['query_id'],
              'pass_number': len(history) + 1, 'started_utc': started,
              'input_sha256': cmp.sha256(original_sql), 'model': args.author, 'request_id': None,
              'stop_reason': None, 'usage': None, 'review': review, 'measurement': measurement,
              'finished_utc': cmp.utc_now()}
    journal.append(entry)
    m = measurement
    line = f'[{args.index}] pass {entry["pass_number"]}: {m["status"]}'
    if m.get('paired_speedup') is not None:
        line += f' first={m["paired_speedup"]:.3f}x ({m["paired_original_ms"]:.1f} -> {m["paired_rewrite_ms"]:.1f} ms)'
    if (m.get('confirmation') or {}).get('paired_speedup') is not None:
        line += f' confirm={m["confirmation"]["paired_speedup"]:.3f}x'
    eq = m.get('equivalence') or {}
    if m['status'] not in ('qualified', 'below_threshold', 'not_confirmed'):
        line += f' | {eq.get("equivalence_reason") or eq.get("error") or m.get("error") or ""}'[:400]
    return line


if __name__ == '__main__':
    main()
