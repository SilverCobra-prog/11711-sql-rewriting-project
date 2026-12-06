# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Check every Effi-SQL reference rewrite against its original on DuckDB.

Effi-SQL's optimized references were written and timed on PostgreSQL. Before they
are used as SFT targets for a DuckDB optimizer, measure each with the manual-pass
rule (scripts/manual_pass_harness.py): exact result equivalence on the benchmark
fixture, then paired timing (one warm-up, 5 alternating runs, medians) and a
confirmation round when the first exceeds 1.1x. Resumable: finished queries are
kept in the output and skipped.

    uv run scripts/verify_effi_references.py
    uv run scripts/verify_effi_references.py --index 551 --sql-file t.sql --reasoning "..."

The second form records a hand-written DuckDB translation of one reference (for
references that use PostgreSQL-only syntax or differ only in output names/types) in
benchmarks/sft/effi_sql_duckdb_translations.jsonl, measured the same way. At most
three translations per query.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manual_pass_harness as cmp  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--split', type=Path, default=cmp.BASE / 'splits/v6')
    parser.add_argument('--output', type=Path, default=cmp.BASE / 'sft/effi_sql_references_duckdb.jsonl')
    parser.add_argument('--threshold', type=float, default=1.1)
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--threads', type=int)
    parser.add_argument('--equivalence-timeout', type=int, default=300)
    parser.add_argument('--timing-timeout', type=int, default=300)
    parser.add_argument('--setup-timeout', type=int, default=120)
    parser.add_argument('--memory-limit', default='12GB')
    parser.add_argument('--index', type=int, help='record a DuckDB translation for this query_index')
    parser.add_argument('--sql-file', type=Path)
    parser.add_argument('--reasoning')
    parser.add_argument('--translations', type=Path, default=cmp.BASE / 'sft/effi_sql_duckdb_translations.jsonl')
    args = parser.parse_args()
    args.allow_empty_results = False
    if args.index is not None:
        return translate(args)

    rows = [r for r in cmp.read_jsonl(args.split / 'ood_test.jsonl') if r['dataset'] == 'effi_sql']
    tasks = {r['query_index']: r for r in cmp.read_jsonl(args.split / 'execution_tasks.jsonl')}
    done = {r['query_index'] for r in cmp.read_jsonl(args.output)} if args.output.exists() else set()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    bench = cmp.Bench(args)
    for n, r in enumerate(sorted(rows, key=lambda r: r['query_index']), 1):
        if r['query_index'] in done:
            continue
        row, task, original_sql = cmp.load_job(r, tasks)
        reference_path = cmp.BASE / 'effi_sql/references' / Path(r['source_path']).name
        reference_sql = reference_path.read_text(encoding='utf-8')
        started = cmp.utc_now()
        try:
            measurement = bench.measure(task, original_sql, reference_sql)
        except Exception as error:  # keep going; record the failure
            measurement = {'status': 'harness_error', 'error': f'{type(error).__name__}: {error}'}
        record = {'query_index': r['query_index'], 'query_id': r['query_id'], 'schema': r['schema'],
                  'input_sha256': r['input_sha256'], 'original_sql': original_sql,
                  'reference_path': str(reference_path.relative_to(cmp.BASE)).replace('\\', '/'),
                  'reference_sql': reference_sql, 'reference_sha256': cmp.sha256(reference_sql),
                  'measurement': measurement, 'started_utc': started, 'finished_utc': cmp.utc_now()}
        with args.output.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + '\n')
        print(f'[{n}/{len(rows)}] {r["query_id"]}: {measurement["status"]} '
              f'{measurement.get("paired_speedup", "")}', flush=True)


def translate(args):
    if not (args.sql_file and args.reasoning):
        raise SystemExit('--index needs --sql-file and --reasoning')
    row = next((r for r in cmp.read_jsonl(args.split / 'ood_test.jsonl')
                if r['query_index'] == args.index and r['dataset'] == 'effi_sql'), None)
    if row is None:
        raise SystemExit(f'{args.index} is not an Effi-SQL test query')
    history = ([r for r in cmp.read_jsonl(args.translations) if r['query_index'] == args.index]
               if args.translations.exists() else [])
    if any(r['measurement']['status'] in ('qualified', 'below_threshold', 'not_confirmed') for r in history):
        raise SystemExit(f'{args.index} already has a verified translation')
    if len(history) >= 3:
        raise SystemExit(f'{args.index} already used 3 translation tries')
    tasks = {r['query_index']: r for r in cmp.read_jsonl(args.split / 'execution_tasks.jsonl')}
    row, task, original_sql = cmp.load_job(row, tasks)
    target = args.sql_file.read_text(encoding='utf-8').strip() + '\n'
    started = cmp.utc_now()
    measurement = cmp.Bench(args).measure(task, original_sql, target)
    record = {'query_index': args.index, 'query_id': row['query_id'], 'try': len(history) + 1,
              'input_sha256': row['input_sha256'], 'target_sql': target, 'target_sha256': cmp.sha256(target),
              'reasoning': args.reasoning, 'author': 'claude-code-manual', 'measurement': measurement,
              'started_utc': started, 'finished_utc': cmp.utc_now()}
    with args.translations.open('a', encoding='utf-8', newline='\n') as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + '\n')
    print(f'[{args.index}] {row["query_id"]} try {record["try"]}: {measurement["status"]} '
          f'{measurement.get("paired_speedup", "")} {(measurement.get("equivalence") or {}).get("equivalence_reason") or ""}')


if __name__ == '__main__':
    main()
