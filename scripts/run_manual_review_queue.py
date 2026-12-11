# /// script
# dependencies = ["duckdb==1.4.3"]
# ///
"""Merge individually authored review files and drain one serial benchmark queue."""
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


def ingest(split, directory):
    source = {r['query_index']: r for r in read_rows(split / 'train.jsonl')}
    path = directory / 'reviews.jsonl'
    reviews = {r['query_index']: r for r in read_rows(path)}
    before = len(reviews)
    for file in sorted((directory / 'agent_reviews').glob('*.reviews.jsonl')):
        try:
            incoming = read_rows(file)
        except json.JSONDecodeError:
            # The author may still be flushing this file; retry next poll.
            continue
        if len({r['query_index'] for r in incoming}) != len(incoming):
            raise ValueError('Duplicate indices in ' + str(file))
        for review in incoming:
            index = review['query_index']
            row = source[index]
            if (review['input_sha256'] != row['input_sha256']
                    or hashlib.sha256(row['sql'].encode()).hexdigest() != row['input_sha256']):
                raise ValueError('Review input checksum differs: ' + str(index))
            if not review.get('reasoning') or not review.get('author'):
                raise ValueError('Review lacks attribution/reasoning: ' + str(index))
            if review['decision'] not in ('candidate', 'no_safe_candidate_identified'):
                raise ValueError('Invalid decision: ' + str(index))
            if review['decision'] == 'candidate' and not review.get('candidate_sql', '').strip():
                raise ValueError('Candidate SQL is absent: ' + str(index))
            if index in reviews and reviews[index] != review:
                raise ValueError('Conflicting/changed completed review: ' + str(index))
            reviews[index] = review
    if len(reviews) != before:
        temporary = path.with_suffix('.jsonl.tmp')
        temporary.write_text(''.join(json.dumps(reviews[i], ensure_ascii=False) + '\n' for i in sorted(reviews)))
        temporary.replace(path)
    return len(reviews) - before, len(reviews), len(source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split-dir', type=Path, default=BASE / 'splits/v3')
    parser.add_argument('--directory', type=Path, default=BASE / 'manual_training/v1')
    parser.add_argument('--watch', action='store_true')
    args = parser.parse_args()
    lock = (args.directory / 'queue.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    while True:
        added, reviewed, total = ingest(args.split_dir, args.directory)
        journal = args.directory / 'measurements.jsonl'
        measured = {r['query_index'] for r in read_rows(journal)}
        if added:
            print(json.dumps(dict(new_reviews=added, reviewed=reviewed, total=total)), flush=True)
            report(args.split_dir, args.directory)
        if reviewed > len(measured):
            subprocess.run([sys.executable, str(Path(__file__).with_name('benchmark_manual_training.py')),
                            '--split-dir', str(args.split_dir), '--reviews', str(args.directory / 'reviews.jsonl'),
                            '--output', str(args.directory)], check=True)
            summary = report(args.split_dir, args.directory)
            print(json.dumps(summary), flush=True)
            measured = {r['query_index'] for r in read_rows(journal)}
        if reviewed == total and len(measured) == total:
            report(args.split_dir, args.directory)
            print('All training queries have an individual review and terminal evaluation record.', flush=True)
            break
        if not args.watch:
            break
        time.sleep(15)


if __name__ == '__main__':
    main()
