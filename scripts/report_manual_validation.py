"""Export complete coverage and evidence for the manual validation-query review."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

from deduplicate_dataset_splits import BASE, checksum, read_rows
from manual_passes import load_evidence, policy, progress, qualified, selected_attempt


def report(split, directory):
    rows = read_rows(split / 'train.jsonl')
    evidence = load_evidence(directory)
    selected = {i: selected_attempt(h) for i, h in evidence['histories'].items()}
    reviews = {i: a['review'] for i, a in selected.items()}
    measurements = {i: a['measurement'] for i, a in selected.items() if a['measurement'] is not None}
    attempts = {i: a['attempt'] for i, a in selected.items()}
    pending_retries = evidence['pending_retries']
    pass_progress = progress(rows, evidence, policy(directory))
    initial_reviews = read_rows(directory / 'reviews.jsonl')
    initial_measurements = read_rows(directory / 'measurements.jsonl')
    initial_complete = (len(initial_reviews) == len(rows)
                        and len(initial_measurements) == len(rows) and not pending_retries)
    inventory, winners = [], []
    for row in rows:
        index = row['query_index']
        review, measured = reviews.get(index), measurements.get(index)
        status = 'pending_manual_review'
        if review:
            if review['input_sha256'] != row['input_sha256']:
                raise ValueError('Review belongs to a different query')
            if review['decision'] == 'no_safe_candidate_identified':
                status = 'reviewed_no_candidate_identified'
            else:
                status = 'candidate_pending_benchmark'
                if measured:
                    if qualified(measured):
                        status = 'confirmed_improvement_over_1_1'
                        winners.append(review)
                    elif measured.get('equivalence_status') != 'equivalent':
                        status = 'candidate_not_verified_equivalent'
                    else:
                        status = 'candidate_no_confirmed_improvement'
        if measured:
            expected = hashlib.sha256(json.dumps(review, sort_keys=True).encode()).hexdigest()
            if measured['review_sha256'] != expected:
                raise ValueError('Measurement review checksum differs')
        item = {k: row[k] for k in ('query_index', 'dataset', 'schema', 'query_id', 'source_path', 'input_sha256')}
        item.update(review_status=status, reasoning=review.get('reasoning', '') if review else '',
                    candidate_sql=review.get('candidate_sql', '') if review else '',
                    review_attempt=attempts.get(index, ''),
                    manual_pass=selected[index]['pass_number'] if index in selected else '')
        for key in ('status', 'equivalence_status', 'equivalence_reason', 'paired_original_ms',
                    'paired_rewrite_ms', 'paired_speedup', 'error'):
            item[key] = measured.get(key, '') if measured else ''
        item['confirmation_speedup'] = (measured.get('confirmation') or {}).get('paired_speedup', '') if measured else ''
        inventory.append(item)
    if set(reviews) - {r['query_index'] for r in rows}:
        raise ValueError('Review ledger contains non-validation queries')
    with (directory / 'query_review.csv').open('w', newline='') as target:
        writer = csv.DictWriter(target, fieldnames=list(inventory[0]))
        writer.writeheader()
        writer.writerows(inventory)
    (directory / 'verified_improvements.jsonl').write_text(
        ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in winners))
    counts = Counter(r['review_status'] for r in inventory)
    summary = dict(validation_queries=len(rows), manually_reviewed_queries=len(reviews),
                   unreviewed_queries=counts['pending_manual_review'],
                   reviewed_candidates=sum(r['decision'] == 'candidate' for r in reviews.values()),
                   measured_candidates=sum(r.get('status') != 'no_candidate' for r in measurements.values()),
                   confirmed_improvements_over_1_1=len(winners),
                   manual_review_complete=len(initial_reviews) == len(rows),
                   initial_coverage_complete=initial_complete,
                   coverage_complete=initial_complete and pass_progress['multi_pass_complete'],
                   initial_reviewed_candidates=sum(r['decision'] == 'candidate' for r in initial_reviews),
                   total_candidate_evaluations=sum(a['measurement'] is not None
                       and a['review']['decision'] == 'candidate'
                       for h in evidence['histories'].values() for a in h),
                   pending_retries=pending_retries, retry_manifest_sha256=evidence['artifact_hashes'],
                   **pass_progress,
                   statuses=dict(counts), validation_manifest_sha256=checksum(split / 'train.jsonl'),
                   reviews_sha256=checksum(directory / 'reviews.jsonl'),
                   measurements_sha256=checksum(directory / 'measurements.jsonl'),
                   caveat='No candidate, failed correctness, missing data and timeout are not proofs that a query is unoptimizable. Timings and equivalence cover the loaded fixture only; no validation queries were removed.')
    (directory / 'coverage.json').write_text(json.dumps(summary, indent=2) + '\n')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split-dir', type=Path, default=BASE / 'manual_validation/v1/split')
    parser.add_argument('--directory', type=Path, default=BASE / 'manual_validation/v1')
    args = parser.parse_args()
    print(json.dumps(report(args.split_dir, args.directory), indent=2))
