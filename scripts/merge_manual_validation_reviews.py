"""Validate and merge immutable, individually authored validation reviews."""
import argparse
import json
from pathlib import Path

from deduplicate_dataset_splits import read_rows


def merge(directory):
    source = directory / 'split' / 'train.jsonl'
    rows = read_rows(source)
    by_index = {row['query_index']: row for row in rows}
    found = {}
    for path in sorted((directory / 'agent_reviews').glob('*.reviews.jsonl')):
        for review in read_rows(path):
            index = review['query_index']
            if index not in by_index:
                raise ValueError(f'Unknown validation query index {index} in {path}')
            if index in found:
                raise ValueError(f'Duplicate validation review for query {index}')
            row = by_index[index]
            if review.get('input_sha256') != row['input_sha256']:
                raise ValueError(f'Input checksum mismatch for query {index}')
            if review.get('decision') not in ('candidate', 'no_safe_candidate_identified'):
                raise ValueError(f'Invalid decision for query {index}')
            if not review.get('reasoning') or not review.get('author'):
                raise ValueError(f'Missing rationale or author for query {index}')
            if review['decision'] == 'candidate' and not review.get('candidate_sql'):
                raise ValueError(f'Missing candidate SQL for query {index}')
            found[index] = review
    ledger = directory / 'reviews.jsonl'
    if ledger.exists():
        existing = {row['query_index']: row for row in read_rows(ledger)}
        for index, review in existing.items():
            if found.get(index) != review:
                raise ValueError(f'Published validation review changed for query {index}')
    if found:
        ledger.write_text(''.join(json.dumps(found[i], ensure_ascii=False) + '\n'
                                  for i in sorted(found)))
    missing = sorted(set(by_index) - set(found))
    return len(found), missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=Path('benchmarks/manual_validation/v1'))
    args = parser.parse_args()
    count, missing = merge(args.directory)
    print(json.dumps(dict(reviewed=count, missing_count=len(missing), missing=missing)))


if __name__ == '__main__':
    main()
