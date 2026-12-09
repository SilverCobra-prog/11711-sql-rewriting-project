"""Paired DuckDB validation metrics, including measured aggregate time reduction."""
import argparse
import json
import math
from pathlib import Path
import statistics
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / 'benchmarks/results/checkpoint-validation-v8'
ARMS = tuple(f'queries-{n:06d}' for n in (200, 400, 600, 740))


def summary(records, expected=100):
    equivalent = [r for r in records if r.get('equivalent')]
    timed = [r for r in equivalent if r.get('speedup') and math.isfinite(r['speedup']) and r['speedup'] > 0]
    speeds = [r['speedup'] for r in timed]
    covered = [r for r in records if r.get('original_ms') and r.get('policy_ms')]
    original = sum(r['original_ms'] for r in covered)
    rewritten = sum(r['policy_ms'] for r in covered)
    return dict(queries=len(records), expected_queries=expected, complete=len(records)==expected,
        equivalent=len(equivalent), equivalence_rate=len(equivalent)/expected,
        timed_equivalent=len(timed), faster=sum(s>1 for s in speeds), slower=sum(s<1 for s in speeds),
        faster_more_than_1p1x=sum(bool(r.get('confirmed_over_1p1')) for r in timed),
        median_speedup=statistics.median(speeds) if speeds else None,
        geometric_mean_speedup=math.exp(statistics.mean(math.log(s) for s in speeds)) if speeds else None,
        timing_coverage=len(covered), total_original_ms=original, total_policy_ms=rewritten,
        total_time_reduction=(1-rewritten/original) if original else None,
        total_time_reduction_policy='unchanged, invalid, inequivalent or unverified rewrites retain original; verified slower rewrites are kept',
        scope='exact identity or strict result equivalence on frozen validation fixtures; query execution only')


def report():
    results = {}
    for arm in ARMS:
        path = WORK / arm / 'evaluation.jsonl'
        rows = [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []
        results[arm] = summary(rows)
    WORK.mkdir(parents=True,exist_ok=True)
    (WORK/'metrics.json').write_text(json.dumps(results,indent=2))
    fmt = lambda x: 'pending' if x is None else f'{x:.3f}x'
    lines=['# Final GRPO checkpoint validation', '',
        'Frozen v8 validation: 100 queries per saved checkpoint (93 SQLStorm, 7 DuckDB). '
        'One greedy trajectory per query, up to three iterative rewrites with original EXPLAIN ANALYZE; no training.', '',
        '| Model | Equivalence Rate | # faster (of equivalent) | # slower (of equivalent) | # faster more than 1.1x | Median speedup | Geometric mean speedup | Total time reduction |',
        '|---|---:|---:|---:|---:|---:|---:|---:|']
    for arm,s in results.items():
        if not s['complete']:
            lines.append(f'| Ministral GRPO {int(arm.split("-")[-1])} training queries | pending ({s["queries"]}/100) | pending | pending | pending | pending | pending | pending |')
        else:
            reduction='unavailable' if s['total_time_reduction'] is None else f'{100*s["total_time_reduction"]:.2f}%'
            lines.append(f'| Ministral GRPO {int(arm.split("-")[-1])} training queries | {100*s["equivalence_rate"]:.1f}% ({s["equivalent"]}/100) | {s["faster"]} | {s["slower"]} | {s["faster_more_than_1p1x"]} | {fmt(s["median_speedup"])} | {fmt(s["geometric_mean_speedup"])} | {reduction} |')
    lines += ['', '## Measurement definitions', '',
        '- Equivalence uses exact SQL identity or strict execution comparison, preserving output columns/types, duplicates, NULLs and specified ordering. Changed rewrites matching only empty results are unverified.',
        '- Timings use warm-up and five alternating original/rewrite executions; speedups use medians. Gains above 1.1x require a second independent round above 1.1x.',
        '- Median and geometric mean include timed equivalent outputs; unchanged SQL is neutral at 1.0x.',
        '- Each verified changed query is retimed against its original in the same paired measurement. Fallback cases use the shared original-only measurements.',
        '- Total time reduction = 100 × (1 − sum(policy latency) / sum(original latency)). This is computed from execution times, not from mean speedups. Failed/unverified rewrites and copies fall back to the original; verified slower rewrites remain slower. Generation and verification overhead are excluded.',
        '- Every model has the same 100-query denominator. Missing original timings are disclosed below rather than silently assigned a latency.', '',
        '| Model | Completed cases | Timed equivalent | Total-time coverage | Original total (ms) | Policy total (ms) |',
        '|---|---:|---:|---:|---:|---:|']
    for arm,s in results.items():
        lines.append(f'| {arm} | {s["queries"]}/100 | {s["timed_equivalent"]}/{s["equivalent"]} | {s["timing_coverage"]}/100 | {s["total_original_ms"]:.3f} | {s["total_policy_ms"]:.3f} |')
    target=ROOT/'benchmarks/experiments/reward-penalty-pilot-20261208/CHECKPOINT_VALIDATION_RESULTS.md'
    target.write_text('\n'.join(lines)+'\n')
    (WORK/'CHECKPOINT_VALIDATION_RESULTS.md').write_text(target.read_text())
    return results


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--arm', choices=ARMS)
    p.add_argument('--report-only',action='store_true')
    args=p.parse_args()
    if args.report_only:
        report(); return
    import manual_pass_harness as harness
    from manual_pass_harness import Bench
    from report_grpo_v2_evaluation import normalized
    # Preserve case inside SQL literals/quoted identifiers. Whitespace-only
    # normalization must never prove that SELECT 'A' equals SELECT 'a'.
    harness.normalized = normalized
    from evaluate_ministral_sft import extract_sql
    rows=[json.loads(l) for l in (ROOT/'benchmarks/results/reward-penalty-validation-v8/prepared/validation_tasks.jsonl').read_text().splitlines()]
    specs={r['query_index']:r for r in map(json.loads,(ROOT/'benchmarks/splits/v8/execution_tasks.jsonl').read_text().splitlines())}
    options=SimpleNamespace(threshold=1.1,repeats=5,threads=2,equivalence_timeout=60,timing_timeout=300,setup_timeout=30,memory_limit='12GB',allow_empty_results=False)
    bench=Bench(options)
    baseline_path=ROOT/'benchmarks/results/reward-penalty-validation-v8/original_timings.jsonl'
    baselines={r['query_index']:r for r in map(json.loads,baseline_path.read_text().splitlines())} if baseline_path.exists() else {}
    for row in rows:
        index=row['query_index']
        if index in baselines: continue
        task={**specs[index], 'sql':row['sql'], 'database':row['local_database'], 'plan':None,'executed_path':''}
        result=bench._timing(task,row['sql'],row['sql'])
        record=dict(query_index=index,input_sha256=row['input_sha256'], status=result.get('status'), original_ms=result.get('paired_original_ms'))
        with baseline_path.open('a') as f:f.write(json.dumps(record)+'\n')
        baselines[index]=record
        print(f'VALIDATION_BASELINE {len(baselines)}/100 query={index} {record["status"]}',flush=True)
    if args.arm is None: report();return
    out=WORK/args.arm
    responses={r['query_index']:r for r in map(json.loads,(out/'responses.jsonl').read_text().splitlines())}
    path=out/'evaluation.jsonl'
    done={r['query_index'] for r in map(json.loads,path.read_text().splitlines())} if path.exists() else set()
    for row in rows:
        index=row['query_index']
        if index in done:continue
        resp=responses[index]
        if resp['input_sha256']!=row['input_sha256']:raise ValueError('Generated response SQL hash differs')
        base=baselines[index]['original_ms']
        r=dict(model=args.arm,query_index=index,input_sha256=row['input_sha256'],original_ms=base,policy_ms=base,equivalent=False,speedup=None,protocol_outcome=resp['protocol_outcome'])
        try:
            sql=extract_sql(resp.get('submitted_sql') or '')
            if normalized(sql)==normalized(row['sql']):
                r.update(status='unchanged',equivalent=True,speedup=1.0)
            else:
                task={**specs[index], 'sql':row['sql'], 'database':row['local_database'], 'plan':None,'executed_path':''}
                measured=bench.measure(task,row['sql'],sql)
                eq=(measured.get('equivalence') or {}).get('equivalence_status')=='equivalent' and measured['status']!='empty_result_unverifiable'
                r.update(status=measured['status'],equivalent=eq,measurement=measured)
                if eq and measured.get('paired_speedup'):
                    r.update(original_ms=measured['paired_original_ms'],policy_ms=measured['paired_rewrite_ms'],speedup=measured['paired_speedup'],confirmed_over_1p1=measured['status']=='qualified')
        except Exception as error:
            r.update(status='no_usable_sql',error=str(error)[:500])
        with path.open('a') as f:f.write(json.dumps(r)+'\n')
        done.add(index)
        print(f'VALIDATION_MEASURE {args.arm} {len(done)}/100 query={index} {r["status"]}',flush=True)
        report()
    report()


if __name__=='__main__': main()
