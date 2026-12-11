"""Queue individually authored passes two/three after unsuccessful prior passes.

This exports review tasks and benchmarks authored SQL; it never invents a SQL
rewrite or infers that a query is optimal. All timing uses the original frozen
runner and the same exclusive queue.lock as the initial evaluation.
"""
import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import time

from deduplicate_dataset_splits import BASE, read_rows
from manual_passes import load_evidence, normalized, plan, policy, qualified, review_hash
from report_manual_validation import report


def atomic_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.jsonl.tmp')
    temporary.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
    temporary.replace(path)


def ingest_pass(rows, directory, number):
    path = directory / 'passes' / f'pass-{number}'
    path.mkdir(parents=True, exist_ok=True)
    ledger = path / 'reviews.jsonl'
    known = {r['query_index']: r for r in read_rows(ledger)} if ledger.exists() else {}
    source = {r['query_index']: r for r in rows}
    evidence = load_evidence(directory)
    for file in sorted((path / 'agent_reviews').glob('*.reviews.jsonl')):
        incoming = read_rows(file)
        if len({r['query_index'] for r in incoming}) != len(incoming):
            raise ValueError('Duplicate indices in ' + str(file))
        for review in incoming:
            index = review['query_index']
            if index in known:
                if known[index] != review:
                    raise ValueError('Published review changed: ' + str(index))
                continue
            row = source[index]
            previous = [a for a in evidence['histories'].get(index, [])
                        if a['pass_number'] == number - 1]
            if not previous or previous[-1]['measurement'] is None:
                raise ValueError('Prior pass has no terminal evidence: ' + str(index))
            if any(qualified(a['measurement']) for a in evidence['histories'][index]):
                raise ValueError('Query already has a confirmed improvement: ' + str(index))
            if (review.get('manual_pass') != number
                    or review.get('prior_review_sha256') != review_hash(previous[-1]['review'])
                    or review['input_sha256'] != row['input_sha256']):
                raise ValueError('Pass/input/prior-review checksum differs: ' + str(index))
            if (review.get('decision') not in ('candidate', 'no_safe_candidate_identified')
                    or not review.get('reasoning') or not review.get('author')):
                raise ValueError('Manual decision, rationale or author missing')
            if review['decision'] == 'candidate':
                sql = normalized(review.get('candidate_sql', ''))
                old = [row['sql']] + [a['review'].get('candidate_sql', '')
                                      for a in evidence['histories'][index]]
                if not sql or sql in {normalized(q) for q in old if q}:
                    raise ValueError('Candidate repeats original/prior SQL: ' + str(index))
            known[index] = review
    atomic_jsonl(ledger, [known[i] for i in sorted(known)])


def prepare(rows, directory):
    maximum = policy(directory)
    for number in range(2, maximum + 1):
        ingest_pass(rows, directory, number)
    evidence = load_evidence(directory)
    plans = plan(rows, evidence, maximum)
    counts = {}
    for number in range(2, maximum + 1):
        for shard in range(3):
            tasks = []
            for row in rows:
                index = row['query_index']
                if (index % 3 != shard or plans[index] !=
                        dict(stage='pending_manual_review', pass_number=number)):
                    continue
                history = evidence['histories'][index]
                tasks.append(dict(**row, manual_pass=number,
                    prior_review_sha256=review_hash(history[-1]['review']),
                    prior_attempts=[dict(pass_number=a['pass_number'], attempt=a['attempt'],
                        review=a['review'], measurement={k: a['measurement'].get(k)
                            for k in ('status', 'equivalence_status', 'equivalence_reason', 'error',
                                      'paired_speedup', 'confirmation', 'comparison_statements')}
                        if a['measurement'] else None) for a in history]))
            name = f'pass-{number}/shard-{shard}'
            atomic_jsonl(directory / 'multi_pass_inputs' / f'pass-{number}' / f'shard-{shard}.jsonl', tasks)
            counts[name] = len(tasks)
    return evidence, plans, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split-dir', type=Path, default=BASE / 'manual_validation/v1/split')
    parser.add_argument('--directory', type=Path, default=BASE / 'manual_validation/v1')
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--watch', action='store_true')
    args = parser.parse_args()
    rows = read_rows(args.split_dir / 'train.jsonl')
    directory = args.directory
    lock = (BASE / 'manual_training/v1/queue.lock').open('a')
    held = False
    status_path = directory / 'multi_pass_status.json'

    def status(phase, **details):
        temporary = status_path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(dict(phase=phase, updated_unix=time.time(),
                                             max_total_passes=policy(directory), **details), indent=2) + '\n')
        temporary.replace(status_path)

    try:
        while True:
            try:
                evidence, plans, counts = prepare(rows, directory)
            except json.JSONDecodeError:
                # A benchmark can be flushing its append-only terminal record.
                if not args.watch:
                    raise
                time.sleep(1)
                continue
            summary = report(args.split_dir, directory)
            if args.prepare_only:
                print(json.dumps(dict(eligible_manual_reviews=counts, summary=summary), indent=2))
                return
            if summary['coverage_complete']:
                status('complete', summary=summary)
                return
            if not summary['initial_coverage_complete']:
                status('waiting_for_initial_evaluations_and_corrections', eligible_manual_reviews=counts)
            else:
                if not held:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        held = True
                    except BlockingIOError:
                        status('waiting_for_serial_queue_lock', eligible_manual_reviews=counts)
                if held:
                    dispatched = False
                    for number in range(2, policy(directory) + 1):
                        path = directory / 'passes' / f'pass-{number}'
                        work = [r for r in read_rows(path / 'reviews.jsonl')
                                if plans[r['query_index']] ==
                                dict(stage='pending_benchmark', pass_number=number)]
                        if not work:
                            continue
                        dispatch = path / 'dispatch.jsonl'
                        atomic_jsonl(dispatch, work)
                        status('benchmarking_manual_pass', manual_pass=number, queued=len(work))
                        subprocess.run([sys.executable,
                            str(Path(__file__).with_name('benchmark_manual_validation.py')),
                            '--split-dir', str(args.split_dir), '--reviews', str(dispatch),
                            '--output', str(path)], check=True)
                        dispatched = True
                        break
                    if dispatched:
                        continue
                    status('waiting_for_individual_manual_reviews', eligible_manual_reviews=counts,
                           summary=summary)
            if not args.watch:
                return
            time.sleep(30)
    except Exception as error:
        status('failed', error=str(error))
        raise


if __name__ == '__main__':
    main()
