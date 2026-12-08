# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Evaluate the Ministral SFT experiments' test rewrites on DuckDB (paired, local).

For every response downloaded by run_colab_ministral_sft.py, extract the SQL and measure
it against the original with the manual-pass harness: exact result equivalence on the
benchmark fixture, then paired timing (warm-up + 5 alternating runs, medians; a second
round when the first exceeds 1.1x). Original and rewrite are timed together on this
machine, so no stored baseline is needed. Resumable.

    uv run scripts/evaluate_ministral_sft.py --results benchmarks/results/ministral-effi-sft
    uv run scripts/evaluate_ministral_sft.py --results benchmarks/results/ministral-effi-sft-l4 --experiments val_base,val_sft150,val_sftall      # validation (150 golden)
"""
import argparse
import json
import math
from pathlib import Path
import re
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manual_pass_harness as cmp  # noqa: E402

EQUIVALENT = {'qualified', 'below_threshold', 'not_confirmed', 'confirmation_error'}


def extract_sql(text):
    """The model's SQL, as the zero-shot pass read it: the whole reply, or a fenced block."""
    text = (text or '').strip()
    fence = re.fullmatch(r'```(?:sql)?\s*\n([\s\S]*?)\n```', text, re.I) or \
        re.search(r'```(?:sql)?\s*\n([\s\S]*?)\n```', text, re.I)
    sql = (fence[1] if fence else text).strip()
    if not sql:
        raise ValueError('empty response')
    import duckdb
    statements = duckdb.connect().extract_statements(sql)
    if not statements or any(str(s.type) not in ('StatementType.SELECT', 'StatementType.EXPLAIN') for s in statements):
        raise ValueError('not a read-only SELECT')
    return sql


def summarize(records):
    out = {}
    for eval_set in sorted({r['eval_set'] for r in records}):
        rows = [r for r in records if r['eval_set'] == eval_set]
        status = {}
        for r in rows:
            status[r['status']] = status.get(r['status'], 0) + 1
        eq = [r for r in rows if r['status'] in EQUIVALENT and r.get('paired_speedup')]
        speed = [r['paired_speedup'] for r in eq]
        # Fallback policy: copies, failures and unverified rewrites keep the original (1.0x).
        fallback = [r['paired_speedup'] if r in eq else 1.0 for r in rows]
        geo = lambda xs: math.exp(sum(map(math.log, xs)) / len(xs)) if xs else None
        # Total time reduction over equivalent rewrites, 100 * (O - R) / R (O, R = summed original
        # and rewrite medians); only records evaluated since the runtimes were stored.
        timed = [r for r in eq if r.get('paired_original_ms') is not None and r.get('paired_rewrite_ms') is not None]
        o_ms = sum(r['paired_original_ms'] for r in timed); r_ms = sum(r['paired_rewrite_ms'] for r in timed)
        out[eval_set] = {
            'queries': len(rows), 'status_counts': status,
            'equivalent_changed': len(eq), 'unchanged_copies': status.get('unchanged', 0),
            'qualified_over_1.1x_both_rounds': status.get('qualified', 0),
            'geomean_paired_speedup_equivalent_changed': geo(speed),
            'median_paired_speedup_equivalent_changed': sorted(speed)[len(speed) // 2] if speed else None,
            'geomean_speedup_with_original_fallback': geo(fallback),
            'equivalence_rate': len(eq) / len(rows),
            'faster_equivalent': sum(x > 1 for x in speed), 'slower_equivalent': sum(x < 1 for x in speed),
            'faster_over_1.1x_first_round': sum(x > 1.1 for x in speed),
            'median_paired_speedup_equivalent_changed_exact': statistics.median(speed) if speed else None,
            'timed_equivalent': len(timed), 'original_total_ms': o_ms if timed else None,
            'rewrite_total_ms': r_ms if timed else None,
            'total_time_reduction_pct_over_rewrite': 100 * (o_ms - r_ms) / r_ms if timed and r_ms else None,
        }
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--results', type=Path, required=True)
    parser.add_argument('--split', type=Path, default=cmp.BASE / 'splits/v7')   # OOD test identical to v6
    parser.add_argument('--experiments', default='base,sft150,sftall')
    parser.add_argument('--threshold', type=float, default=1.1)
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--threads', type=int)
    parser.add_argument('--equivalence-timeout', type=int, default=300)
    parser.add_argument('--timing-timeout', type=int, default=300)
    parser.add_argument('--setup-timeout', type=int, default=120)
    parser.add_argument('--memory-limit', default='12GB')
    args = parser.parse_args()
    args.allow_empty_results = False

    # Test queries, plus the held-out validation queries for the val_* experiments.
    test = {r['query_index']: r for f in ('ood_test.jsonl', 'validation.jsonl', 'id_test.jsonl')
            if (args.split / f).exists() for r in cmp.read_jsonl(args.split / f)}
    tasks = {r['query_index']: r for r in cmp.read_jsonl(args.split / 'execution_tasks.jsonl')}
    bench = cmp.Bench(args)
    summary = {}
    for name in [e for e in args.experiments.split(',') if e]:
        responses_path = args.results / name / 'responses.jsonl'
        if not responses_path.exists():
            print(f'{name}: no responses at {responses_path}; skipped', flush=True)
            continue
        out_path = args.results / name / 'evaluation.jsonl'
        done = {(r['eval_set'], r['query_index']): r for r in cmp.read_jsonl(out_path)} if out_path.exists() else {}
        responses = cmp.read_jsonl(responses_path)
        for n, resp in enumerate(responses, 1):
            key = (resp['eval_set'], resp['query_index'])
            if key in done:
                continue
            row, task, original_sql = cmp.load_job(test[resp['query_index']], tasks)
            if resp['input_sha256'] != row['input_sha256']:
                raise ValueError(f'{key}: response was generated for different SQL')
            record = {'eval_set': resp['eval_set'], 'query_index': resp['query_index'], 'dataset': resp['dataset'],
                      'query_id': resp['query_id'], 'finish_reason': resp['finish_reason']}
            try:
                sql = extract_sql(resp['text']) if resp['finish_reason'] == 'stop' else None
                if sql is None:
                    raise ValueError(f'generation finished with {resp["finish_reason"]}')
            except Exception as error:
                record.update(status='no_usable_sql', error=str(error)[:300])
            else:
                m = bench.measure(task, original_sql, sql)
                record.update(status=m['status'], rewrite_sql=sql, paired_speedup=m.get('paired_speedup'),
                              confirmation_speedup=(m.get('confirmation') or {}).get('paired_speedup'),
                              # first-round medians, for total time reduction
                              paired_original_ms=m.get('paired_original_ms'), paired_rewrite_ms=m.get('paired_rewrite_ms'),
                              equivalence=m.get('equivalence'))
            with out_path.open('a', encoding='utf-8', newline='\n') as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + '\n')
            done[key] = record
            print(f'{name} [{n}/{len(responses)}] {key}: {record["status"]} {record.get("paired_speedup") or ""}', flush=True)
        summary[name] = summarize(list(done.values()))
    path = args.results / 'evaluation_summary.json'
    previous = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}   # keep other experiments
    path.write_text(json.dumps({**previous, **summary}, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
