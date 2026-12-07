"""Re-time each equivalent v7 validation rewrite against its original and save the median
times, so total time reduction can be computed (evaluate_ministral_sft.py keeps only the
speedup ratio). Same harness and settings as that script's first timing round: warm-up plus
5 alternating runs, medians. Run every model in one session so their totals are comparable.
Resumable.

    uv run --with duckdb==1.4.3 python scripts/retime_equivalent_rewrites.py .         benchmarks/qwen35_val_zero_shot/retime_equivalent.jsonl         qwen=benchmarks/qwen35_val_zero_shot/evaluation.jsonl         ministral=benchmarks/sft/ministral_effi_results/val_base/evaluation.jsonl
"""
import argparse
import json
from pathlib import Path
import sys

EQ = {'qualified', 'below_threshold', 'not_confirmed', 'confirmation_error'}


def main():
    repo = Path(sys.argv[1])
    out = Path(sys.argv[2])
    sources = dict(a.split('=', 1) for a in sys.argv[3:])
    sys.path.insert(0, str(repo / 'scripts'))
    import manual_pass_harness as cmp
    args = argparse.Namespace(threshold=1.1, repeats=5, threads=None, equivalence_timeout=300,
                              timing_timeout=300, setup_timeout=120, memory_limit='12GB',
                              allow_empty_results=False)
    split = repo / 'benchmarks/splits/v7'
    rows = {r['query_index']: r for r in cmp.read_jsonl(split / 'validation.jsonl')}
    tasks = {r['query_index']: r for r in cmp.read_jsonl(split / 'execution_tasks.jsonl')}
    bench = cmp.Bench(args)
    done = {(r['model'], r['query_index']) for r in cmp.read_jsonl(out)} if out.exists() else set()
    for model, path in sources.items():
        for rec in cmp.read_jsonl(path):
            if rec['status'] not in EQ or (model, rec['query_index']) in done:
                continue
            row, task, original_sql = cmp.load_job(rows[rec['query_index']], tasks)
            t = bench._timing(task, original_sql, rec['rewrite_sql'])
            result = {'model': model, 'query_index': rec['query_index'], 'dataset': rec['dataset'],
                      'status': t.get('status'), 'original_ms': t.get('paired_original_ms'),
                      'rewrite_ms': t.get('paired_rewrite_ms'), 'speedup': t.get('paired_speedup'),
                      'eval_speedup': rec['paired_speedup']}
            with out.open('a', encoding='utf-8', newline='\n') as s:
                s.write(json.dumps(result) + '\n')
            print(model, rec['query_index'], result['status'], result['original_ms'], result['rewrite_ms'], flush=True)


if __name__ == '__main__':
    main()
