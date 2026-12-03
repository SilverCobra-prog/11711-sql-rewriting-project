"""Build v4 with every SQLStorm/DuckDB query in train and OOD-only test."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import fcntl

from deduplicate_dataset_splits import BASE, checksum, read_rows
from filter_dataset_context import PROMPT_LIMIT, PromptCounter
from manual_passes import load_evidence, qualified, selected_attempt


def dump_rows(rows):
    return ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows)


def build(source_v2, source_v3, output, tokenizer_path):
    source_v2, source_v3, output = source_v2.resolve(), source_v3.resolve(), output.resolve()
    if output in (source_v2, source_v3):
        raise ValueError('Output must be separate; source splits are immutable')
    if output.exists() and any(output.iterdir()):
        existing_path = output / 'summary.json'
        if not existing_path.exists():
            raise ValueError('Existing output is not a verified v4 build')
        existing = json.loads(existing_path.read_text())
        if existing.get('version') != 'v4' or existing.get('parent_version') != 'v3':
            raise ValueError('Existing output is not a v4 child of v3')
        for name, expected in existing['manifest_sha256'].items():
            if checksum(output / name) != expected:
                raise ValueError(f'Existing v4 output changed: {name}')
    for source in (source_v2, source_v3):
        meta = json.loads((source / 'summary.json').read_text())
        for name, expected in meta['manifest_sha256'].items():
            if checksum(source / name) != expected:
                raise ValueError(f'Frozen source changed: {source / name}')

    v2_parts = {name: read_rows(source_v2 / f'{name}.jsonl')
                for name in ('train', 'validation', 'id_test', 'ood_test')}
    v3_parts = {name: read_rows(source_v3 / f'{name}.jsonl')
                for name in ('train', 'validation', 'id_test', 'ood_test')}
    in_distribution = [row for name in ('train', 'validation', 'id_test')
                       for row in v2_parts[name]
                       if row['dataset'] in ('sqlstorm', 'duckdb')]
    ood = v3_parts['ood_test']
    if len(in_distribution) != 5249 or len(ood) != 571:
        raise ValueError('Unexpected v2/v3 source population')
    if any(row['dataset'] in ('sqlstorm', 'duckdb') for row in ood):
        raise ValueError('OOD test unexpectedly contains in-distribution rows')
    train = sorted(({**row, 'split': 'train'} for row in in_distribution),
                   key=lambda row: row['query_index'])
    ood = sorted(ood, key=lambda row: row['query_index'])
    all_rows = train + ood
    if len({row['query_index'] for row in all_rows}) != len(all_rows):
        raise ValueError('Duplicate query index across train and OOD test')
    if len({row['leakage_group'] for row in train}) != len(train):
        raise ValueError('Duplicate SQL leakage group within new training pool')

    tokenizer_path = tokenizer_path.resolve()
    counter = PromptCounter(tokenizer_path, source_v3 / 'chat_template.jinja')
    old_counts = {row['query_index']: row
                  for row in read_rows(source_v3 / 'prompt_token_counts.jsonl')}
    prompts = []
    for row in train:
        prior = old_counts.get(row['query_index'])
        tokens = prior['prompt_tokens'] if prior else counter(row['sql'])
        original_split = prior.get('split') if prior else row.get('original_split', row.get('split'))
        if prior:
            original_split = prior['split']
        prompts.append({
            'query_index': row['query_index'], 'query_id': row['query_id'],
            'dataset': row['dataset'], 'source_split': original_split,
            'split': 'train', 'input_sha256': row['input_sha256'],
            'prompt_tokens': tokens, 'prior_pilot_prompt_limit': PROMPT_LIMIT,
            'within_prior_pilot_prompt_budget': tokens <= PROMPT_LIMIT,
            'included_in_v4_training': True,
        })
    max_prompt = max(row['prompt_tokens'] for row in prompts)
    if max_prompt >= 262144:
        raise ValueError('A training prompt exceeds the native model context limit')

    task_source = {row['query_index']: row
                   for row in read_rows(source_v2 / 'execution_tasks.jsonl')}
    selected = {row['query_index'] for row in all_rows}
    if not selected <= set(task_source):
        raise ValueError('Execution task manifest does not cover new splits')
    tasks = [task_source[index] for index in sorted(selected)]

    # Confirmed rewrites are sourced only from the frozen v3 training review ledger.
    training_evidence = load_evidence(BASE / 'manual_training/v1')
    validation_evidence = load_evidence(BASE / 'manual_validation/v1')
    histories = {**training_evidence['histories'], **validation_evidence['histories']}
    golden, silver = [], []
    restored = {row['query_index']: row
                for row in read_rows(source_v3 / 'removed_for_context.jsonl')}
    for row in train:
        history = histories.get(row['query_index'], [])
        winners = [attempt for attempt in history if qualified(attempt['measurement'])]
        if winners:
            winner = selected_attempt(winners)
            measured = winner['measurement']
            review = winner['review']
            golden.append({**row, 'original_sql': row['sql'],
                'rewrite_sql': review['candidate_sql'],
                'confirmed_speedup': measured['paired_speedup'],
                'confirmation_speedup': measured['confirmation']['paired_speedup'],
                'manual_pass': winner['pass_number'],
                'review_reasoning': review['reasoning'],
                'review_sha256': measured['review_sha256'],
                'qualification': 'equivalent on benchmark fixture and >1.1x in both timing rounds'})
        else:
            candidate_attempts = sum(a['review']['decision'] == 'candidate' for a in history)
            latest = history[-1] if history else None
            silver.append({**row, 'rewrite_status': 'not_confirmed_over_1_1x',
                'candidate_attempts': candidate_attempts,
                'latest_manual_pass': latest['pass_number'] if latest else None,
                'latest_review_decision': latest['review']['decision'] if latest else None,
                'latest_measurement_status': (latest['measurement'] or {}).get('status')
                    if latest else None,
                'reason': 'No rewrite has passed the full confirmation criterion; this is not proof of optimality.'})

    contents = {path.name: path.read_bytes() for path in source_v3.iterdir()
                if path.is_file() and path.name != 'summary.json'}
    contents.update({
        'train.jsonl': dump_rows(train).encode(),
        'train.indices.json': (json.dumps([r['query_index'] for r in train], indent=2) + '\n').encode(),
        'validation.jsonl': b'', 'validation.indices.json': b'[]\n',
        'id_test.jsonl': b'', 'id_test.indices.json': b'[]\n',
        'ood_test.jsonl': dump_rows(ood).encode(),
        'test.jsonl': dump_rows(ood).encode(),
        'ood_test.indices.json': (json.dumps([r['query_index'] for r in ood], indent=2) + '\n').encode(),
        'test.indices.json': (json.dumps([r['query_index'] for r in ood], indent=2) + '\n').encode(),
        'execution_tasks.jsonl': dump_rows(tasks).encode(),
        'prompt_token_counts.jsonl': dump_rows(sorted(prompts, key=lambda r: r['query_index'])).encode(),
        'removed_for_context.jsonl': b'',
        'restored_for_context.jsonl': dump_rows([
            {**restored[r['query_index']], 'restored_in_v4_training': True}
            for r in train if r['query_index'] in restored]).encode(),
        'golden.jsonl': dump_rows(golden).encode(),
        'golden.indices.json': (json.dumps([r['query_index'] for r in golden], indent=2) + '\n').encode(),
        'silver.jsonl': dump_rows(silver).encode(),
        'silver.indices.json': (json.dumps([r['query_index'] for r in silver], indent=2) + '\n').encode(),
        'README.md': (f"""# Dataset split v4

This version combines every SQLStorm and DuckDB benchmark query from v2's
training, validation, and ID-test partitions into one training pool. It keeps
only the OOD benchmark families in the test split. The v3 split remains frozen.

| Split | Queries |
| --- | ---: |
| Training | {len(train)} |
| Golden training subset | {len(golden)} |
| Silver training subset | {len(silver)} |
| Validation | 0 |
| ID test | 0 |
| OOD test | {len(ood)} |

`golden.jsonl` contains training rows with a verified equivalent rewrite that
exceeded 1.1x in both timing rounds. It uses completed v3 training results and
completed validation first-pass measurements. Each row preserves the original SQL and
adds `rewrite_sql` plus timing and review evidence. `silver.jsonl` contains all
remaining training rows; absence of a confirmed rewrite is not proof that a
query is unoptimizable. Golden and silver are disjoint and together cover
`train.jsonl`.

All {len(train)} SQLStorm/DuckDB source queries are included, including the 16
rows previously excluded from v3 by the pilot prompt budget. The largest full
prompt is {max_prompt:,} tokens, below the model's 262,144-token native context.
Some prompts exceed the previous 3,072-token pilot input limit; training runs
must be configured for the actual prompt lengths. `prompt_token_counts.jsonl`
records each training row's size, and `restored_for_context.jsonl` identifies
the 16 restored v3 rows.

The OOD test set has {len(ood)} queries from the held-out benchmark families.
The 500+ in-distribution queries formerly in ID test are now training data, so
they are no longer held-out evaluation examples. Use v4 explicitly in training
and evaluation code.
""").encode(),
    })
    parent = json.loads((source_v3 / 'summary.json').read_text())
    summary = {
        **{key: parent[key] for key in ('seed', 'source_catalog_sha256', 'source_lock_sha256',
            'grouping', 'deduplication', 'group_leakage_count', 'other_dataset_overlap_count',
            'other_datasets_checked', 'excluded_indices', 'musicbrainz_included',
            'effi_sql_reference_examples_in_prompt', 'ood_scope')},
        'version': 'v4', 'parent_version': 'v3',
        'parent_summary_sha256': checksum(source_v3 / 'summary.json'),
        'source_v2_summary_sha256': checksum(source_v2 / 'summary.json'),
        'train_definition': 'All SQLStorm and DuckDB benchmark rows from v2 train, validation and ID test; includes the 16 rows restored from the v3 context-filter exclusion list.',
        'test_definition': 'OOD benchmark families only; ID test rows are moved into training.',
        'total_queries': len(all_rows), 'test_queries': len(ood),
        'counts': {name: dict(Counter(row['dataset'] for row in rows)) for name, rows in
                   (('train', train), ('validation', []), ('id_test', []), ('ood_test', ood))},
        'totals': {'train': len(train), 'validation': 0, 'id_test': 0, 'ood_test': len(ood)},
        'test_total': len(ood), 'golden_count': len(golden), 'silver_count': len(silver),
        'golden_rule': 'Training query with a verified equivalent rewrite whose first and confirmation paired speedups both exceed 1.1x in the frozen DuckDB benchmark protocol.',
        'golden_evidence': {
            'scope': 'Completed v3 training results and completed validation first-pass measurements. Former ID-test rows have no rewrite evidence and remain silver.',
            'initial_reviews_sha256': checksum(BASE / 'manual_training/v1/reviews.jsonl'),
            'initial_measurements_sha256': checksum(BASE / 'manual_training/v1/measurements.jsonl'),
            'pass_2_reviews_sha256': checksum(BASE / 'manual_training/v1/passes/pass-2/reviews.jsonl'),
            'pass_2_measurements_sha256': checksum(BASE / 'manual_training/v1/passes/pass-2/measurements.jsonl'),
            'pass_3_reviews_sha256': checksum(BASE / 'manual_training/v1/passes/pass-3/reviews.jsonl'),
            'pass_3_measurements_sha256': checksum(BASE / 'manual_training/v1/passes/pass-3/measurements.jsonl'),
            'validation_reviews_sha256': checksum(BASE / 'manual_validation/v1/reviews.jsonl'),
            'validation_measurements_sha256': checksum(BASE / 'manual_validation/v1/measurements.jsonl'),
            'validation_protocol_sha256': checksum(BASE / 'manual_validation/v1/protocol.json'),
        },
        'context_filter': {
            'native_model_context_tokens': 262144,
            'max_full_prompt_tokens_in_training': max_prompt,
            'over_native_context_count': sum(r['prompt_tokens'] > 262144 for r in prompts),
            'prior_pilot_prompt_limit': PROMPT_LIMIT,
            'over_prior_pilot_prompt_limit_count': sum(not r['within_prior_pilot_prompt_budget'] for r in prompts),
            'note': 'All source rows are retained as requested. Some exceed the earlier 3072-token pilot prompt limit, so training runs must configure sufficient context; none exceeds the native model context.',
        },
        'runner_sha256': checksum(Path(__file__)),
        'manifest_sha256': {name: hashlib.sha256(content).hexdigest()
                            for name, content in sorted(contents.items())},
    }
    contents['summary.json'] = (json.dumps(summary, indent=2) + '\n').encode()
    output.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        (output / name).write_bytes(content)
    return summary


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-v2', type=Path, default=BASE / 'splits/v2')
    parser.add_argument('--source-v3', type=Path, default=BASE / 'splits/v3')
    parser.add_argument('--output', type=Path, default=BASE / 'splits/v4')
    parser.add_argument('--tokenizer', type=Path,
                        default=BASE / 'results/qwen35-9b-zero-shot-test-v1/tokenizer.json')
    args = parser.parse_args()
    # Hold the shared benchmark lock while taking the evidence snapshot and
    # writing golden labels, so no in-flight timing record can race the export.
    lock = (BASE / 'manual_training/v1/queue.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = build(args.source_v2, args.source_v3, args.output, args.tokenizer)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
