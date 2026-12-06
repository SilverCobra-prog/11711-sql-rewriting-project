"""Freeze the 740-query RL cutoff and move its untrained golden tail to ID test."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'benchmarks/splits/v7'
DESTINATION = ROOT / 'benchmarks/splits/v8'
RUN = 'ministral-base-iterative-grpo-golden-v3'


def read(name):
    return [json.loads(line) for line in (SOURCE / name).read_text().splitlines() if line.strip()]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def write_rows(path, rows):
    path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))


def build(stop_receipt):
    stop = json.loads(stop_receipt.read_text())
    ledger = stop['ledger']
    golden = read('golden.jsonl')
    expected = [r['query_index'] for r in golden[:740]]
    assert ledger['optimizer_step'] == 185 and ledger['completed_training_prompts'] == 740
    assert ledger['golden_sha256'] == sha(SOURCE / 'golden.jsonl')
    assert ledger['cumulative_query_indices'] == expected
    assert stop['checkpoint'] == f'{RUN}/checkpoints/checkpoint-185'
    assert not DESTINATION.exists(), 'v8 already exists; do not overwrite a frozen split'
    remaining = golden[740:]
    held_ids = {r['query_index'] for r in remaining}
    assert len(remaining) == 35
    original_train = read('train.jsonl')
    train = [r for r in original_train if r['query_index'] not in held_ids]
    by_id = {r['query_index']: r for r in original_train}
    id_test = [{**by_id[r['query_index']], 'split': 'id_test'} for r in remaining]
    silver, validation, ood = read('silver.jsonl'), read('validation.jsonl'), read('ood_test.jsonl')
    assert {r['query_index'] for r in train} == set(expected) | {r['query_index'] for r in silver}
    partitions = [train, validation, id_test, ood]
    for i, rows in enumerate(partitions):
        for other in partitions[:i]:
            assert not {r['query_index'] for r in rows} & {r['query_index'] for r in other}
            assert not {r['input_sha256'] for r in rows} & {r['input_sha256'] for r in other}
    shutil.copytree(SOURCE, DESTINATION)
    for name, rows in [('train', train), ('golden', golden[:740]), ('id_test', id_test)]:
        write_rows(DESTINATION / f'{name}.jsonl', rows)
        write_json(DESTINATION / f'{name}.indices.json', [r['query_index'] for r in rows])
    # Reference rewrites remain available only for evaluation, never as model context.
    write_rows(DESTINATION / 'id_test.references.jsonl', remaining)
    write_json(DESTINATION / 'rl_training_cutoff.json', stop)
    (DESTINATION / 'README.md').write_text('''# Dataset split v8: compute-budget cutoff\n\nThe final RL model is **checkpoint 185**, trained on the first **740 v7 golden\nqueries** in the frozen training order. The remaining **35 golden queries** move\nfrom training to a separate **in-distribution test set**. v7 remains frozen so the\ntraining run, its query ledgers, and its checkpoint checksums remain reproducible.\n\n| Partition | Queries |\n| --- | ---: |\n| Training pool | 4988 |\n| Golden training subset (used by this RL run) | 740 |\n| Silver training subset (not used by this RL run) | 4248 |\n| Validation | 100 |\n| In-distribution test | 35 |\n| Out-of-distribution test | 271 |\n\n`id_test.jsonl` contains original SQL only. `id_test.references.jsonl` preserves\nverified rewrites as evaluation references; never expose them in a model prompt.\n`test.jsonl` and `ood_test.jsonl` remain the same 271 OOD queries, without Effi-SQL.\nReport ID and OOD results separately. `execution_tasks.jsonl` retains their fixtures.\n\nThis ID set was selected **after training began**, by truncating the original\nordered golden pool for a compute budget, rather than by a prespecified random\nsplit. Its queries have no gradient updates in checkpoint 185; later discarded updates
may have processed some of them. Related SQL\ntemplates/schemas may occur in training. Do not present it as a prespecified,\nfamily-isolated holdout. Historical golden-addition logs contain these rows and\nare evidence only; training membership is defined by this version's manifests.\n\n`rl_training_cutoff.json` records the stopped App, exact checkpoint and cumulative\n740 trained query IDs. The earlier 200/400 checkpoints and local download receipts\ncontinue to use their original v7 identities.\n''')
    summary = json.loads((SOURCE / 'summary.json').read_text())
    summary.update(version='v8', parent_version='v7', parent_summary_sha256=sha(SOURCE / 'summary.json'),
                   train_definition='v7 training pool with the 35 untrained golden tail queries moved to ID test.',
                   golden_count=740, silver_count=len(silver),
                   test_definition='test.jsonl/ood_test.jsonl: 271 OOD benchmark queries. id_test.jsonl: 35 untrained golden-tail queries; report separately.',
                   total_held_out_test_queries=len(id_test) + len(ood))
    for name, rows in [('train', train), ('validation', validation), ('id_test', id_test), ('ood_test', ood)]:
        summary['totals'][name] = len(rows)
        summary['counts'][name] = dict(sorted(Counter(r['dataset'] for r in rows).items()))
    summary['total_queries'] = sum(len(rows) for rows in partitions)
    summary['rl_training_cutoff'] = {
        'run': RUN, 'checkpoint': stop['checkpoint'], 'optimizer_steps': 185,
        'trained_golden_queries': 740, 'original_planned_golden_queries': len(golden),
        'trained_indices_file': 'golden.indices.json', 'untrained_id_test_indices_file': 'id_test.indices.json',
        'selection': 'Post-hoc ordered tail selected by a compute-budget cutoff; not a randomized family-isolated holdout.',
        'source_golden_sha256': ledger['golden_sha256'], 'stopped_utc': stop['stopped_utc'],
    }
    train_ids = {r['query_index'] for r in train}
    tokens = [r['prompt_tokens'] for r in read('prompt_token_counts.jsonl')
              if r['query_index'] in train_ids]
    summary['context_filter']['max_full_prompt_tokens_in_training'] = max(tokens)
    summary['context_filter']['over_prior_pilot_prompt_limit_count'] = sum(n > 3072 for n in tokens)
    summary['manifest_sha256'] = {p.name: sha(p) for p in sorted(DESTINATION.iterdir())
                                 if p.is_file() and p.name != 'summary.json'}
    write_json(DESTINATION / 'summary.json', summary)
    print(json.dumps({'train': len(train), 'golden': 740, 'silver': len(silver),
                      'validation': len(validation), 'id_test': len(id_test), 'ood_test': len(ood)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stop-receipt', type=Path, required=True)
    args = parser.parse_args()
    build(args.stop_receipt)
