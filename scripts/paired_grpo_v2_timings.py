# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Repeat paired timings for verified changed GRPO v2 SQL on native databases."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
import multiprocessing as mp
from pathlib import Path
import queue
import statistics
import sys
import tempfile
import threading
import time

from report_grpo_v2_evaluation import normalized


def timed(con, statements):
    elapsed = 0.0; counts = []
    for statement in statements:
        count = 0; start = time.perf_counter()
        con.execute(statement)
        while batch := con.fetchmany(10000): count += len(batch)
        elapsed += time.perf_counter() - start
        counts.append(count)
    return elapsed * 1000, counts


def measure(con, original, candidate, repeats=5):
    left = con.extract_statements(original); right = con.extract_statements(candidate)
    if not left or len(left) != len(right) or any(str(s.type) != 'StatementType.SELECT' for s in left + right):
        raise ValueError('Paired timing requires matching read-only SELECT statement counts')
    _, expected_left = timed(con, left)
    _, expected_right = timed(con, right)
    samples = {'original': [], 'rewrite': []}
    for i in range(repeats):
        order = [('original', left, expected_left), ('rewrite', right, expected_right)]
        if i % 2: order.reverse()
        for label, statements, counts in order:
            milliseconds, observed = timed(con, statements)
            if observed != counts:
                raise ValueError('Result cardinality changed across repeated executions')
            samples[label].append(milliseconds)
    baseline = statistics.median(samples['original']); rewrite = statistics.median(samples['rewrite'])
    return {'status': 'ok', 'paired_original_ms': baseline, 'paired_rewrite_ms': rewrite,
            'paired_speedup': baseline / rewrite, 'samples_ms': samples,
            'repeats': repeats, 'original_row_counts': expected_left, 'rewrite_row_counts': expected_right}


def worker(channel, task, settings, original_sql, checkout, repeats):
    sys.path.insert(0, str(Path(checkout) / 'scripts'))
    import execute_all_queries as runner
    previous = runner.execute_phase
    def phase(con, sql, timeout, **kwargs):
        if kwargs.get('phase_name', 'query') != 'query':
            return previous(con, sql, timeout, **kwargs)
        timer = threading.Timer(timeout, con.interrupt)
        timer.daemon = True; timer.start()
        try:
            return measure(con, original_sql, sql, repeats)
        finally:
            timer.cancel(); timer.join()
    runner.execute_phase = phase
    runner.child(channel, task, settings)


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=root / 'benchmarks/qwen35_9b_colab_grpo3_v2_rewrites.csv')
    parser.add_argument('--run', type=Path, default=root / 'benchmarks/results/qwen35-9b-colab-nf4-grpo3-v2-test-v1')
    parser.add_argument('--checkout', type=Path, default=Path('/private/tmp/sql-grpo-v2-evaluation'))
    parser.add_argument('--output', type=Path, default=root / 'benchmarks/qwen35_9b_colab_grpo3_v2_paired_changed_native.csv')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args(); csv.field_size_limit(2**31 - 1)
    rows = list(csv.DictReader(args.input.open(newline='')))
    tasks = {r['query_index']: r['task'] for r in map(json.loads, (args.run / 'inputs.jsonl').read_text().splitlines())}
    all_changed = [r for r in rows if r['equivalence_status'] == 'equivalent'
                   and r['baseline_status'] == r['rewritten_status'] == 'ok'
                   and normalized(r['input_sql']) != normalized(r['rewritten_sql'])]
    selected = [r for r in all_changed if tasks[int(r['query_index'])].get('plan') is None
                and tasks[int(r['query_index'])]['database'] != ':memory:']
    if args.limit: selected = selected[:args.limit]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    journal = args.output.with_suffix('.jsonl')
    source_hash = hashlib.sha256(args.input.read_bytes()).hexdigest()
    observed = {r['query_index']: r for r in map(json.loads, journal.read_text().splitlines())} if journal.exists() else {}
    if any(r['source_sha256'] != source_hash for r in observed.values()):
        raise ValueError('Paired timing source changed on resume')
    context = mp.get_context('spawn')
    with journal.open('a') as stream:
        for row in selected:
            index = int(row['query_index'])
            if index in observed: continue
            task = {**tasks[index], 'sql': row['rewritten_sql']}
            with tempfile.TemporaryDirectory(prefix='grpo-paired-') as temporary:
                scratch = Path(temporary) / 'scratch'; scratch.mkdir()
                settings = dict(threads=None, memory='1000000TB', spill='-1', profile=False,
                                scratch=scratch, timeout=120, setup_timeout=120, case_timeout=120)
                channel = context.Queue()
                process = context.Process(target=worker, args=(channel, task, settings, row['input_sql'], str(args.checkout), 5))
                process.start()
                try:
                    result = channel.get(timeout=130)
                except queue.Empty:
                    result = {'status': 'timeout'}
                finally:
                    process.join(2)
                    if process.is_alive(): process.terminate(); process.join(5)
                    if process.is_alive(): process.kill(); process.join()
                    channel.close()
            record = {'query_index': index, 'dataset': row['dataset'], 'split': row['split'],
                      'source_sha256': source_hash, **result}
            observed[index] = record
            stream.write(json.dumps(record) + '\n'); stream.flush()
            print(f'{len(observed)}/{len(selected)}: {index} {result["status"]}', flush=True)
    keys = ['query_index', 'dataset', 'split', 'status', 'paired_original_ms', 'paired_rewrite_ms', 'paired_speedup', 'repeats', 'samples_ms', 'error']
    with args.output.open('w', newline='') as target:
        writer = csv.DictWriter(target, fieldnames=keys); writer.writeheader()
        for row in selected:
            r = observed[int(row['query_index'])]
            writer.writerow({k: json.dumps(r[k]) if k == 'samples_ms' and k in r else r.get(k, '') for k in keys})
    good = [r for r in observed.values() if r['status'] == 'ok']
    summary = {'selected_cases': len(selected), 'verified_changed_cases_in_full_test': len(all_changed),
        'fixture_cases_excluded': len(all_changed) - len(selected),
        'statuses': dict(Counter(r['status'] for r in observed.values())), 'repeats': 5,
        'source_sha256': source_hash, 'worker_checkout': str(args.checkout),
        'scope': 'Verified changed SQL on native databases only. One warm-up each, five alternating paired executions; medians. Same local worker settings as the full run, without profiler overhead. Not an all-test-set speedup.'}
    if good:
        ratios = [r['paired_speedup'] for r in good]
        baseline = sum(r['paired_original_ms'] for r in good); rewrite = sum(r['paired_rewrite_ms'] for r in good)
        summary.update(geometric_mean_speedup=math.exp(statistics.mean(math.log(v) for v in ratios)),
            median_speedup=statistics.median(ratios), ratio_of_total_median_times=baseline / rewrite,
            original_total_median_ms=baseline, rewrite_total_median_ms=rewrite,
            faster=sum(v > 1 for v in ratios), slower=sum(v < 1 for v in ratios),
            speedup_over_1_1=sum(v > 1.1 for v in ratios), slowdown_below_1_over_1_1=sum(v < 1/1.1 for v in ratios))
    args.output.with_suffix('.summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__': main()
