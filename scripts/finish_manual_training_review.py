"""Finish the serial review queue and its explicitly staged correction attempts.

Can be started while run_manual_review_queue.py is active: both use queue.lock,
so this process waits without starting a competing benchmark.
"""
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from deduplicate_dataset_splits import BASE, read_rows
from report_manual_training import report
from run_manual_review_queue import ingest


def review_hash(review):
    return hashlib.sha256(json.dumps(review, sort_keys=True).encode()).hexdigest()


def correction_attempts(directory):
    """Validate requests and create immutable, content-addressed retry inputs."""
    requests = directory / 'retry_requests.json'
    for request in json.loads(requests.read_text()) if requests.exists() else []:
        review = json.loads((directory / request['review_file']).read_text())
        digest = review_hash(review)
        if digest != request['review_sha256'] or review['query_index'] != request['query_index']:
            raise ValueError('Correction request checksum/index differs')
        attempt = directory / 'retries' / f"query-{review['query_index']}-{digest[:12]}"
        attempt.mkdir(parents=True, exist_ok=True)
        path = attempt / 'reviews.jsonl'
        if path.exists():
            if read_rows(path) != [review]:
                raise ValueError('Correction attempt changed after creation')
        else:
            path.write_text(json.dumps(review, ensure_ascii=False) + '\n')
        yield attempt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split-dir', type=Path, default=BASE / 'splits/v3')
    parser.add_argument('--directory', type=Path, default=BASE / 'manual_training/v1')
    args = parser.parse_args()
    directory = args.directory
    status_path = directory / 'run_status.json'

    def status(phase, **details):
        record = dict(phase=phase, updated_unix=time.time(), **details)
        temporary = status_path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(record, indent=2) + '\n')
        temporary.replace(status_path)

    def benchmark(reviews, output):
        subprocess.run([sys.executable, str(Path(__file__).with_name('benchmark_manual_training.py')),
                        '--split-dir', str(args.split_dir), '--reviews', str(reviews),
                        '--output', str(output)], check=True)

    lock = (directory / 'queue.lock').open('a')
    status('waiting_for_existing_serial_queue')
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            time.sleep(15)
    try:
        while True:
            _, reviewed, total = ingest(args.split_dir, directory)
            measured = len({r['query_index'] for r in read_rows(directory / 'measurements.jsonl')})
            status('finishing_initial_attempts', reviewed=reviewed, evaluated=measured, total=total)
            if measured < reviewed:
                benchmark(directory / 'reviews.jsonl', directory)
            for attempt in correction_attempts(directory):
                status('finishing_correction_attempt', attempt=str(attempt.relative_to(directory)))
                benchmark(attempt / 'reviews.jsonl', attempt)
            summary = report(args.split_dir, directory)
            if summary.get('initial_coverage_complete', summary['coverage_complete']):
                status('complete', summary=summary)
                print(json.dumps(summary), flush=True)
                return
            status('waiting_for_individual_reviews', summary=summary)
            time.sleep(15)
    except Exception as error:
        status('failed', error=str(error))
        raise


if __name__ == '__main__':
    main()
