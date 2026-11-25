# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Collect the explicitly authorized query-24 retry without replacing attempt one."""
import base64
import csv
import json
import time

import duckdb

from benchmark_duckdb import BASE
from blind_rewrite_pass import digest, extract_candidate
from query_diagnostics import save


def main():
    run = BASE / 'results/qwen35-9b-colab-nf4-test-v1'
    retry = run / 'retry-interrupted'
    request = json.loads((retry / 'request.json').read_text())
    log = BASE / 'results/colab-cli-a100/retry-query24.log'
    deadline = time.monotonic() + 1800
    while True:
        lines = log.read_text().splitlines()
        markers = [line.split('RETRY_RESULT_BASE64=', 1)[1] for line in lines
                   if line.startswith('RETRY_RESULT_BASE64=')]
        if markers:
            if len(markers) != 1:
                raise ValueError('Expected exactly one retry output')
            break
        if time.monotonic() >= deadline:
            raise TimeoutError('No completed retry output; original record preserved')
        time.sleep(10)
    record = json.loads(base64.b64decode(markers[0], validate=True))
    original = json.loads((retry / 'original-interrupted.json').read_text())
    for field in ('request_key', 'input_sha256', 'model_id', 'model_revision', 'experiment'):
        if record[field] != original[field]:
            raise ValueError('Retry provenance differs: ' + field)
    if digest(request['input_sql']) != record['input_sha256']:
        raise ValueError('Retry input SQL changed')
    if record.get('rewrite_attempt') != 2:
        raise ValueError('Retry must retain its attempt number')
    response = record['response']
    try:
        with duckdb.connect() as con:
            sql = extract_candidate({'stopReason': 'end_turn' if response['finish_reason'] == 'stop'
                else 'max_tokens', 'output': {'message': {'content': [{'text': response['content']}]}}},
                con, request['input_sql'])
        record.update(status='generated', candidate_sql=sql, candidate_sha256=digest(sql))
    except (ValueError, duckdb.Error) as error:
        record.update(status='invalid_generation', error=str(error))
    save(retry / 'response.json', record)
    public = BASE / 'qwen35_9b_colab_nf4_interruption_retry.json'
    save(public, {'query_index': 24, 'dataset': 'dsb', 'query_id': 'multi_block_queries/query039.tpl',
        'original_attempt': json.loads((retry / 'original-interrupted.json').read_text()),
        'retry_attempt': record, 'benchmark_status': 'pending_serialized_evaluation'
            if record['status'] == 'generated' else 'no_valid_candidate',
        'notes': 'Same zero-shot prompt; no execution or correctness feedback. Original frozen pass retained.'})
    if record['status'] == 'generated':
        target = BASE / 'rewrites/qwen35_9b_colab_retry_000024.sql'
        target.parent.mkdir(exist_ok=True)
        target.write_text(record['candidate_sql'])
    else:
        target = BASE / 'rewrites/qwen35_9b_colab_retry_000024.invalid.sql'
        target.parent.mkdir(exist_ok=True)
        target.write_text(record['response']['content'])
        output = BASE / 'qwen35_9b_colab_nf4_interruption_retry.csv'
        summary = {'query_index': 24, 'dataset': 'dsb',
            'query_id': 'multi_block_queries/query039.tpl', 'rewrite_attempt': 2,
            'shot_count': 0, 'generation_status': record['status'],
            'generation_ms': record['generation_ms'], 'error': record.get('error', ''),
            'rewritten_status': 'not_executed_invalid_generation',
            'equivalence_status': 'not_verified', 'optimization_verified': False,
            'model_id': record['model_id'], 'model_revision': record['model_revision'],
            'rewritten_sql': record['response']['content']}
        with output.open('w', newline='') as target:
            writer = csv.DictWriter(target, fieldnames=list(summary))
            writer.writeheader()
            writer.writerow(summary)
    print(json.dumps({'query_index': 24, 'retry_status': record['status'], 'saved': str(public)}), flush=True)


if __name__ == '__main__':
    main()
