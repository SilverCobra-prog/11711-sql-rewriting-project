"""Evidence and eligibility for individually authored, bounded rewrite passes."""
from collections import Counter
import hashlib
import json
import re

from deduplicate_dataset_splits import checksum, read_rows


def qualified(measured):
    return bool(measured and measured.get('status') == 'ok'
                and measured.get('equivalence_status') == 'equivalent'
                and measured.get('qualified_improvement')
                and measured.get('paired_speedup', 0) > 1.1
                and (measured.get('confirmation') or {}).get('paired_speedup', 0) > 1.1)


def review_hash(review):
    return hashlib.sha256(json.dumps(review, sort_keys=True).encode()).hexdigest()


def normalized(sql):
    # Conservative duplicate guard; individual review still must establish a
    # substantive new approach and preserve every literal value.
    return re.sub(r'\s+', '', sql).rstrip(';').lower()


def load_evidence(directory):
    histories = {}
    artifact_hashes = {}
    measured_hashes = set()
    protocol = json.loads((directory / 'protocol.json').read_text())

    def attempt(path, label, number):
        reviews_path = path / 'reviews.jsonl'
        if not reviews_path.exists():
            return
        reviews = read_rows(reviews_path)
        measured_path = path / 'measurements.jsonl'
        measured = read_rows(measured_path) if measured_path.exists() else []
        if len({r['query_index'] for r in reviews}) != len(reviews):
            raise ValueError('Duplicate review index: ' + str(path))
        if len({r['query_index'] for r in measured}) != len(measured):
            raise ValueError('Duplicate measurement index: ' + str(path))
        if measured and path != directory:
            if json.loads((path / 'protocol.json').read_text()) != protocol:
                raise ValueError('Retry benchmark protocol differs: ' + str(path))
        by_index = {r['query_index']: r for r in reviews}
        measurements = {r['query_index']: r for r in measured}
        if set(measurements) - set(by_index):
            raise ValueError('Measurement without a review: ' + str(path))
        for review in reviews:
            index = review['query_index']
            result = measurements.get(index)
            if result and result['review_sha256'] != review_hash(review):
                raise ValueError('Measurement review checksum differs')
            if result:
                measured_hashes.add(review_hash(review))
            histories.setdefault(index, []).append(dict(
                pass_number=number, attempt=label, review=review, measurement=result))
        if path != directory and measured_path.exists():
            artifact_hashes[label] = {name: checksum(path / name)
                                     for name in ('reviews.jsonl', 'measurements.jsonl', 'protocol.json')}

    attempt(directory, 'initial', 1)
    for path in sorted((directory / 'retries').glob('*')):
        if path.is_dir():
            attempt(path, str(path.relative_to(directory)), 1)
    # Staged correction inputs without measurements do not replace pass one yet.
    for index in histories:
        histories[index] = [a for a in histories[index]
                            if a['attempt'] == 'initial' or a['measurement'] is not None]
    requests_path = directory / 'retry_requests.json'
    requests = json.loads(requests_path.read_text()) if requests_path.exists() else []
    pending_retries = [r['query_index'] for r in requests if r['review_sha256'] not in measured_hashes]
    for number in (2, 3):
        path = directory / 'passes' / f'pass-{number}'
        attempt(path, f'passes/pass-{number}', number)
    return dict(histories=histories, artifact_hashes=artifact_hashes, pending_retries=pending_retries)


def plan(rows, evidence, max_passes):
    if not 1 <= max_passes <= 3:
        raise ValueError('Expected one to three total passes')
    pending_corrections = set(evidence['pending_retries'])
    plans = {}
    for row in rows:
        index = row['query_index']
        history = evidence['histories'].get(index, [])
        if any(qualified(a['measurement']) for a in history):
            plans[index] = dict(stage='confirmed', pass_number=None)
            continue
        if index in pending_corrections:
            plans[index] = dict(stage='pending_correction', pass_number=1)
            continue
        by_pass = {a['pass_number']: a for a in history}
        for number in range(1, max_passes + 1):
            current = by_pass.get(number)
            if current is None:
                plans[index] = dict(stage='pending_manual_review', pass_number=number)
                break
            if current['measurement'] is None:
                plans[index] = dict(stage='pending_benchmark', pass_number=number)
                break
        else:
            plans[index] = dict(stage='exhausted', pass_number=max_passes)
    return plans


def policy(directory):
    path = directory / 'pass_policy.json'
    number = json.loads(path.read_text())['max_total_passes'] if path.exists() else 1
    if not 1 <= number <= 3:
        raise ValueError('Expected one to three total passes')
    return number


def progress(rows, evidence, max_passes):
    plans = plan(rows, evidence, max_passes)
    stages = Counter(p['stage'] for p in plans.values())
    return dict(max_total_passes=max_passes,
                stopped_after_confirmed_improvement=stages['confirmed'],
                exhausted_without_verified_improvement=stages['exhausted'],
                pending_manual_reviews_by_pass=dict(Counter(
                    p['pass_number'] for p in plans.values() if p['stage'] == 'pending_manual_review')),
                pending_benchmarks_by_pass=dict(Counter(
                    p['pass_number'] for p in plans.values() if p['stage'] == 'pending_benchmark')),
                multi_pass_complete=all(p['stage'] in ('confirmed', 'exhausted') for p in plans.values()))


def selected_attempt(history):
    winners = [a for a in history if qualified(a['measurement'])]
    if winners:
        return max(winners, key=lambda a: min(a['measurement']['paired_speedup'],
                                             a['measurement']['confirmation']['paired_speedup']))
    return history[-1] if history else None
