# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Validate and time individually reviewed validation rewrites on identical fixtures."""
import argparse
from collections import Counter
import hashlib
import json
import multiprocessing as mp
from pathlib import Path
import queue
import statistics
import tempfile
import threading
import time

from benchmark_duckdb import BASE, checksum
from deduplicate_dataset_splits import read_rows
from paired_grpo_v2_timings import measure
from result_equivalence import compare_results
from report_grpo_v2_evaluation import normalized


def evaluate(con, original, candidate, workspace, repeats=7):
    # Explicitly keep the requested production optimizer policy for both sides.
    con.execute('PRAGMA enable_optimizer')
    if normalized(original) == normalized(candidate):
        return dict(status='unchanged', equivalence_status='equivalent',
                    equivalence_scope='identical_sql', qualified_improvement=False)
    result = compare_results(con, original, candidate, workspace)
    if result['equivalence_status'] != 'equivalent':
        return {**result, 'qualified_improvement': False}
    first = measure(con, original, candidate, repeats)
    confirmation = measure(con, original, candidate, repeats) if first['paired_speedup'] > 1.1 else None
    return {**result, **first, 'confirmation': confirmation,
            'qualified_improvement': bool(confirmation and confirmation['paired_speedup'] > 1.1),
            'optimizer_enabled': True, 'speedup_threshold': 1.1}


def worker(channel, task, candidate, settings, repeats):
    import execute_all_queries as runner
    previous = runner.execute_phase

    def phase(con, sql, timeout, **kwargs):
        if kwargs.get('phase_name', 'query') != 'query':
            return previous(con, sql, timeout, **kwargs)
        notes = set()
        rewritten = runner.localized(candidate, Path.cwd(), notes) if task['plan'] is not None else candidate
        # A fresh comparison database is private to this worker.
        with tempfile.TemporaryDirectory(dir=settings['scratch']) as workspace:
            timer = threading.Timer(timeout, con.interrupt)
            timer.daemon = True
            timer.start()
            try:
                return evaluate(con, sql, rewritten, workspace, repeats)
            finally:
                timer.cancel()
                timer.join()
    runner.execute_phase = phase
    runner.child(channel, task, settings)


def run_one(task, candidate, timeout, repeats):
    context = mp.get_context('spawn')
    with tempfile.TemporaryDirectory(prefix='manual-rewrite-') as directory:
        settings = dict(threads=2, memory='4GB', spill='10GB', profile=False,
                        scratch=Path(directory), timeout=timeout, setup_timeout=timeout,
                        case_timeout=timeout)
        channel = context.Queue()
        process = context.Process(target=worker, args=(channel, task, candidate, settings, repeats))
        process.start()
        try:
            result = channel.get(timeout=timeout + 10)
        except queue.Empty:
            result = {'status': 'timeout', 'equivalence_status': 'not_verified',
                      'qualified_improvement': False, 'error': 'Whole-case deadline exceeded'}
        finally:
            process.join(1)
            if process.is_alive():
                process.terminate()
                process.join(2)
            if process.is_alive():
                process.kill()
                process.join()
            channel.close()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split-dir', type=Path, default=BASE / 'manual_validation/v1/split')
    parser.add_argument('--reviews', type=Path, default=BASE / 'manual_validation/v1/reviews.jsonl')
    parser.add_argument('--output', type=Path, default=BASE / 'manual_validation/v1')
    parser.add_argument('--timeout', type=float, default=120)
    parser.add_argument('--repeats', type=int, default=7)
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.timeout <= 0 or args.repeats < 3:
        parser.error('Require a positive timeout and at least three paired repetitions')
    rows = read_rows(args.split_dir / 'train.jsonl')
    by_index = {r['query_index']: r for r in rows}
    tasks = {r['query_index']: r for r in read_rows(args.split_dir / 'execution_tasks.jsonl')}
    reviews = read_rows(args.reviews)
    if len({r['query_index'] for r in reviews}) != len(reviews):
        raise ValueError('Each validation query must have one review record')
    for review in reviews:
        row = by_index[review['query_index']]
        if review['input_sha256'] != row['input_sha256'] or not review.get('reasoning'):
            raise ValueError('Review input checksum changed or reasoning absent')
        if review['decision'] not in ('candidate', 'no_safe_candidate_identified'):
            raise ValueError('Unknown manual review decision')
        if review['decision'] == 'candidate' and not review.get('candidate_sql'):
            raise ValueError('Candidate SQL is absent')
    args.output.mkdir(parents=True, exist_ok=True)
    journal = args.output / 'measurements.jsonl'
    measured = {r['query_index']: r for r in read_rows(journal)} if journal.exists() else {}
    protocol = dict(validation_manifest_sha256=checksum(args.split_dir / 'train.jsonl'),
                    runner_sha256=checksum(Path(__file__)),
                    equivalence_sha256=checksum(Path(__file__).with_name('result_equivalence.py')),
                    timing_sha256=checksum(Path(__file__).with_name('paired_grpo_v2_timings.py')),
                    worker_sha256=checksum(Path(__file__).with_name('execute_all_queries.py')),
                    optimizer_enabled=True, threads=2, memory='4GB', spill='10GB',
                    case_timeout=args.timeout, repeats=args.repeats, threshold=1.1,
                    confirmation_required=True, scope='Validation only; equivalence checked on loaded data')
    protocol_path = args.output / 'protocol.json'
    if protocol_path.exists() and json.loads(protocol_path.read_text()) != protocol:
        raise ValueError('Benchmark protocol changed; use a fresh output directory')
    protocol_path.write_text(json.dumps(protocol, indent=2) + '\n')
    work = reviews[:args.limit] if args.limit else reviews
    for review in work:
        index = review['query_index']
        review_hash = hashlib.sha256(json.dumps(review, sort_keys=True).encode()).hexdigest()
        if index in measured:
            if measured[index]['review_sha256'] != review_hash:
                raise ValueError('Review changed after measurement; use a fresh output directory')
            continue
        if review['decision'] == 'no_safe_candidate_identified':
            result = dict(status='no_candidate', qualified_improvement=False,
                          note='Manual review found no safe candidate; this is not proof of optimality')
        else:
            row = by_index[index]
            task = dict(tasks[index])
            if task['database'] != ':memory:':
                task['database'] = str(BASE / task['database'])
            task.update(sql=row['sql'], source_sql=(BASE / row['source_path']).read_text(),
                        executed_path=str(BASE / row['source_path']))
            result = run_one(task, review['candidate_sql'], args.timeout, args.repeats)
        record = dict(query_index=index, review_sha256=review_hash, **result)
        with journal.open('a') as target:
            target.write(json.dumps(record, ensure_ascii=False) + '\n')
        measured[index] = record
        print(json.dumps({k: record.get(k) for k in ('query_index', 'status', 'equivalence_status',
                                                     'paired_speedup', 'qualified_improvement')}), flush=True)
        summary = dict(validation_queries=len(rows), reviewed_queries=len(reviews),
                       unreviewed_queries=len(rows) - len(reviews), evaluated_queries=len(measured),
                       statuses=dict(Counter(r['status'] for r in measured.values())),
                       improvements_over_1_1=[i for i, r in measured.items() if r.get('qualified_improvement')],
                       complete=len(measured) == len(rows), **protocol)
        (args.output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')


if __name__ == '__main__':
    main()
