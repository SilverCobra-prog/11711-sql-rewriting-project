"""Frozen three-shot prompts and portable import for the test-only Colab run."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil

from benchmark_duckdb import BASE, checksum
from blind_rewrite_pass import INSTRUCTION, digest, export_candidates, read_jsonl
from colab_zero_shot import MODEL, REVISION, now
from query_diagnostics import save
from sagemaker_zero_shot import prepare as prepare_zero

EXPERIMENT = 'qwen35-9b-colab-nf4-three-shot-test-v1'
EXAMPLES = BASE / 'few_shot/v1/examples.json'
EXAMPLES_SHA256 = '40b00d3446f202cf433e8a836cd3e88f35de21e5378335c8e8a9a7eb0df3449d'
SHOT_COUNT = 3
INSTRUCTION_FEW = INSTRUCTION.replace(
    'You have no tools, examples, execution feedback, or additional database context.',
    'Use the three training examples below as demonstrations. You have no tools, '
    'execution feedback about the target query, or additional target database context.')


def load_examples():
    if checksum(EXAMPLES) != EXAMPLES_SHA256:
        raise ValueError('Frozen training examples changed')
    data = json.loads(EXAMPLES.read_text())
    examples = data['examples']
    if len(examples) != SHOT_COUNT or len({e['query_index'] for e in examples}) != SHOT_COUNT:
        raise ValueError('Expected three distinct training examples')
    tests = read_jsonl(BASE / 'splits/v1/test.jsonl')
    for example in examples:
        if example['split'] != 'train' or any(
                t['query_index'] == example['query_index'] or
                t['input_sha256'] == example['input_sha256'] or
                t['leakage_group'] == example['leakage_group'] for t in tests):
            raise ValueError('Example overlaps the held-out population')
        for field, hash_field in [('input_sql', 'input_sha256'), ('rewritten_sql', 'rewritten_sha256')]:
            if digest(example[field]) != example[hash_field]:
                raise ValueError('Example SQL checksum differs')
        if example['evidence']['equivalence']['equivalence_status'] != 'equivalent' or \
                example['evidence']['speedup'] <= 1:
            raise ValueError('Example lacks successful historical verification')
    train = BASE / 'splits/v1/train.jsonl'
    if train.exists():
        if checksum(train) != data['train_manifest_sha256']:
            raise ValueError('Training manifest changed')
        members = {r['query_index']: r for r in read_jsonl(train)}
        for example in examples:
            member = members[example['query_index']]
            if member['input_sha256'] != example['input_sha256'] or member['split'] != 'train':
                raise ValueError('Training provenance differs')
    return examples


def request_for(sql, examples):
    demonstrations = '\n\n'.join(
        f'Example {i}:\nOriginal SQL:\n{e["input_sql"]}\nOptimized SQL:\n'
        f'{e["rewritten_sql"]}\nExplanation: {e["explanation"]}'
        for i, e in enumerate(examples, 1))
    content = INSTRUCTION_FEW + '\n' + demonstrations + \
        '\n\nNow rewrite the target query. Return only its complete SQL.\n<sql>\n' + sql + '\n</sql>'
    return {'model': MODEL, 'messages': [{'role': 'user', 'content': content}],
        'temperature': 0.0, 'max_tokens': 8192, 'seed': 0,
        'chat_template_kwargs': {'enable_thinking': False},
        'stream': True, 'stream_options': {'include_usage': True}}


def prepare(run):
    examples = load_examples()
    # Reuse the exact frozen population and path rebuilding. Never alter the
    # zero-shot run or mix its response keys into this experiment.
    inputs, _, original = prepare_zero(run / '_frozen-input-reference')
    requests = {}
    for row in inputs:
        body = request_for(row['input_sql'], examples)
        key = digest(json.dumps({'revision': REVISION, 'body': body}, sort_keys=True))
        row['request_key'] = key
        row['task']['executed_path'] = str(run / 'original-inputs' / f'{row["query_index"]:06d}.sql')
        requests.setdefault(key, {'request_key': key, 'input_sql': row['input_sql'],
            'input_sha256': row['input_sha256'], 'request': body})
    for name, rows in [('inputs.jsonl', inputs), ('requests.jsonl', requests.values())]:
        content = ''.join(json.dumps(r) + '\n' for r in rows)
        target = run / name
        if target.exists() and target.read_text() != content:
            raise ValueError('Existing few-shot input changed: ' + name)
        target.write_text(content)
    receipt = {**original, 'experiment': EXPERIMENT, 'shot_count': SHOT_COUNT,
        'instruction_sha256': digest(INSTRUCTION_FEW), 'examples_sha256': EXAMPLES_SHA256,
        'example_indices': [e['query_index'] for e in examples],
        **{n + '_sha256': checksum(run / n) for n in ('inputs.jsonl', 'requests.jsonl')}}
    save(run / 'prepare.json', receipt)
    protocol = {'experiment': EXPERIMENT, 'model_id': MODEL,
        'model_revision': REVISION, 'quantization': 'bitsandbytes-nf4-double-quant',
        'compute_dtype': 'float16', 'shot_count': SHOT_COUNT, 'rewrite_attempt': 1,
        'max_new_tokens': 8192, 'context_limit': 32768,
        'test_manifest_sha256': receipt['test_manifest_sha256'], 'examples_sha256': EXAMPLES_SHA256}
    protocol_path = run / 'colab_protocol.json'
    if protocol_path.exists() and json.loads(protocol_path.read_text()) != protocol:
        raise ValueError('Existing few-shot protocol differs')
    save(protocol_path, protocol)
    (run / 'responses').mkdir(exist_ok=True)
    return inputs, list(requests.values()), receipt


def validate_record(row, record):
    if any(record.get(k) != v for k, v in {
            'request_key': row['request_key'], 'input_sha256': row['input_sha256'],
            'model_id': MODEL, 'model_revision': REVISION, 'experiment': EXPERIMENT,
            'shot_count': SHOT_COUNT, 'examples_sha256': EXAMPLES_SHA256}.items()):
        raise ValueError('Few-shot response provenance differs')
    if record['status'] == 'generated' and digest(record['candidate_sql']) != record['candidate_sha256']:
        raise ValueError('Few-shot candidate checksum changed')


def publish(run, requests, records=None, export=True):
    outcomes = Counter()
    for row in requests:
        path = run / 'responses' / (row['request_key'] + '.json')
        record = records.get(row['request_key']) if records is not None else \
            json.loads(path.read_text()) if path.exists() else None
        if record is None:
            continue
        validate_record(row, record)
        outcomes[record['status']] += 1
    save(run / 'generation_progress.json', {'experiment': EXPERIMENT, 'updated_utc': now(),
        'queries': 1121, 'unique_requests': len(requests), 'saved_requests': sum(outcomes.values()),
        'shot_count': SHOT_COUNT, 'outcomes': dict(outcomes)})
    print(json.dumps({'saved_requests': sum(outcomes.values()), 'outcomes': dict(outcomes)}), flush=True)
    if export:
        export_candidates(run)
    return sum(outcomes.values()) == len(requests)


def import_results(source, run):
    if source.resolve() == run.resolve():
        raise ValueError('Import source and destination must differ')
    _, requests, receipt = prepare(run)
    protocol = json.loads((source / 'colab_protocol.json').read_text())
    if protocol != json.loads((run / 'colab_protocol.json').read_text()):
        raise ValueError('Imported few-shot protocol differs')
    if read_jsonl(source / 'requests.jsonl') != requests:
        raise ValueError('Imported few-shot prompts differ')
    for row in requests:
        src = source / 'responses' / (row['request_key'] + '.json')
        if not src.exists():
            continue
        validate_record(row, json.loads(src.read_text()))
        dst = run / 'responses' / src.name
        if dst.exists() and checksum(src) != checksum(dst):
            raise ValueError('Refusing to replace a saved few-shot outcome')
        shutil.copy2(src, dst)
    if publish(run, requests):
        save(run / 'generation_complete.json', {'phase': 'complete', **protocol})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'import'])
    parser.add_argument('--work-dir', type=Path, default=BASE / 'results' / EXPERIMENT)
    parser.add_argument('--source', type=Path)
    args = parser.parse_args()
    if args.action == 'import':
        if not args.source:
            parser.error('import requires --source')
        import_results(args.source, args.work_dir.resolve())
    else:
        prepare(args.work_dir.resolve())


if __name__ == '__main__':
    main()
