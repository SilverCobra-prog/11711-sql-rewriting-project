"""Build dataset split v7: v6 with a held-out validation set of 100 golden queries.

v6 has no validation set, so anything tuned on held-out data (choosing an SFT adapter,
an RL checkpoint, a reward setting) would have to use the test set. v7 moves 100
golden queries into validation.jsonl and removes every training row that is a near
copy of one, so training data cannot leak into validation:

- validation: 100 golden rows drawn at random (seed 11711) from the v6 golden queries
  whose prompt fits the 3,500-token budget (split counter); rows are kept whole,
  including the verified rewrite_sql;
- removed: training rows whose SQL, or golden rewrite, has token-trigram Jaccard
  similarity >= 0.7 (after alias/quote/case normalization and literal masking, as in
  scripts/check_test_contamination.py) with a validation query's SQL or rewrite.
  These rows are in neither training nor validation; removed_for_validation_overlap.jsonl
  lists each with its closest validation query.

Train, golden, silver, their indices, execution tasks and prompt token counts drop the
removed rows; train/golden/silver also drop the validation rows (execution tasks and
prompt token counts keep them, for evaluation).

Test set: the 300 Effi-SQL queries are removed from test.jsonl / ood_test.jsonl (and
their indices), leaving 271 (JOB, TPC-DS, DSB, TPC-H). Effi-SQL is SFT training data
for the Ministral models (benchmarks/MINISTRAL_SFT.md), so it can no longer serve as
test data; removed_from_test.jsonl lists the queries. Their execution tasks stay.
v6 keeps the full 571-query test set for models that never saw Effi-SQL.

All other files are byte-identical to v6. v6 stays frozen, but its golden.jsonl (and the
golden_additions_* evidence logs in both splits) contain the validation queries: train
only on v7's train/golden/silver.

    python scripts/make_split_v7.py && python scripts/check_test_contamination.py --split v7
"""
import hashlib
import json
import random
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_test_contamination import shingles, tokens  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SRC, DST = ROOT / 'benchmarks/splits/v6', ROOT / 'benchmarks/splits/v7'
SIZE, SEED, MAX_PROMPT_TOKENS, THRESHOLD = 100, 11711, 3500, 0.7
TEST_EXCLUDED = {'effi_sql': 'Effi-SQL is SFT training data for the Ministral models (benchmarks/MINISTRAL_SFT.md)'}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def write_jsonl(path, rows):
    with path.open('w', encoding='utf-8', newline='\n') as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')


def filter_jsonl(name, drop):
    """Drop rows by rewriting only the kept lines, so their bytes stay identical to v6."""
    lines = (SRC / name).read_text(encoding='utf-8').splitlines(keepends=True)
    kept = [line for line in lines if not line.strip() or json.loads(line)['query_index'] not in drop]
    (DST / name).write_text(''.join(kept), encoding='utf-8', newline='')
    return len(lines) - len(kept)


def jaccard(a, b):
    return len(a & b) / len(a | b) if a | b else 0.0


def main():
    if DST.exists():
        raise SystemExit(f'{DST} exists; delete it to rebuild')
    train = {r['query_index']: r for r in read_jsonl(SRC / 'train.jsonl')}
    golden_rows = sorted(read_jsonl(SRC / 'golden.jsonl'), key=lambda r: r['query_index'])
    golden = {r['query_index']: r for r in golden_rows}
    test = read_jsonl(SRC / 'ood_test.jsonl')
    tokens_by_index = {r['query_index']: r['prompt_tokens'] for r in read_jsonl(SRC / 'prompt_token_counts.jsonl')}

    eligible = [r for r in golden_rows if tokens_by_index[r['query_index']] <= MAX_PROMPT_TOKENS]
    validation = sorted(random.Random(SEED).sample(eligible, SIZE), key=lambda r: r['query_index'])
    val_ids = {r['query_index'] for r in validation}

    # Every validation text (original and verified rewrite) against every remaining training text.
    val_texts = [(r['query_index'], field, shingles(tokens(r[field], True)))
                 for r in validation for field in ('sql', 'rewrite_sql')]
    removed = {}
    for i, row in sorted(train.items()):
        if i in val_ids:
            continue
        fields = ['sql'] + (['rewrite_sql'] if i in golden else [])
        best = None
        for field in fields:
            text = golden[i][field] if field == 'rewrite_sql' else row['sql']
            sh = shingles(tokens(text, True))
            for vi, vfield, vsh in val_texts:
                s = jaccard(sh, vsh)
                if best is None or s > best[0]:
                    best = (s, field, vi, vfield)
        if best[0] >= THRESHOLD:
            removed[i] = best
    drop = val_ids | set(removed)

    shutil.copytree(SRC, DST, ignore=shutil.ignore_patterns('validation_golden*'))
    dropped = {name: filter_jsonl(name, drop) for name in ('train.jsonl', 'golden.jsonl', 'silver.jsonl')}
    dropped.update({name: filter_jsonl(name, set(removed))
                    for name in ('execution_tasks.jsonl', 'prompt_token_counts.jsonl')})
    assert dropped['train.jsonl'] == len(drop) and dropped['golden.jsonl'] + dropped['silver.jsonl'] == len(drop)
    assert dropped['execution_tasks.jsonl'] == dropped['prompt_token_counts.jsonl'] == len(removed)
    for name in ('train', 'golden', 'silver'):
        write_json(DST / f'{name}.indices.json',
                   [i for i in json.loads((SRC / f'{name}.indices.json').read_text()) if i not in drop])
    write_jsonl(DST / 'validation.jsonl', validation)
    write_json(DST / 'validation.indices.json', sorted(val_ids))
    write_jsonl(DST / 'removed_for_validation_overlap.jsonl', [{
        'query_index': i, 'dataset': train[i]['dataset'], 'query_id': train[i]['query_id'],
        'v6_subset': 'golden' if i in golden else 'silver', 'input_sha256': train[i]['input_sha256'],
        'similarity': round(s, 4), 'training_text': field, 'matching_validation_query_index': vi,
        'matching_validation_text': vfield, 'matching_validation_query_id': train[vi]['query_id'],
    } for i, (s, field, vi, vfield) in sorted(removed.items())])

    # Test set without the datasets used as SFT training data.
    test_removed = {r['query_index']: r for r in test if r['dataset'] in TEST_EXCLUDED}
    for name in ('test.jsonl', 'ood_test.jsonl'):
        assert filter_jsonl(name, set(test_removed)) == len(test_removed)
    for name in ('test', 'ood_test'):
        write_json(DST / f'{name}.indices.json',
                   [i for i in json.loads((SRC / f'{name}.indices.json').read_text()) if i not in test_removed])
    write_jsonl(DST / 'removed_from_test.jsonl', [{
        'query_index': i, 'dataset': r['dataset'], 'query_id': r['query_id'], 'input_sha256': r['input_sha256'],
        'reason': TEST_EXCLUDED[r['dataset']]} for i, r in sorted(test_removed.items())])
    test = read_jsonl(DST / 'ood_test.jsonl')
    assert read_jsonl(DST / 'test.jsonl') == test and not {r['dataset'] for r in test} & set(TEST_EXCLUDED)

    # Partition checks.
    tr = read_jsonl(DST / 'train.jsonl')
    g, s = read_jsonl(DST / 'golden.jsonl'), read_jsonl(DST / 'silver.jsonl')
    ti, gi, si = ({r['query_index'] for r in rows} for rows in (tr, g, s))
    test_ids = {r['query_index'] for r in test}
    assert gi.isdisjoint(si) and gi | si == ti
    assert ti.isdisjoint(val_ids) and ti.isdisjoint(removed) and ti.isdisjoint(test_ids)
    assert val_ids.isdisjoint(test_ids) and val_ids <= set(golden)
    tasks = {r['query_index'] for r in read_jsonl(DST / 'execution_tasks.jsonl')}
    assert val_ids <= tasks and ti <= tasks

    removed_golden = sorted(i for i in removed if i in golden)
    readme = (SRC / 'README.md').read_text(encoding='utf-8')
    readme = readme.replace('# Dataset split v6\n', '# Dataset split v7\n', 1)
    intro = (
        f'v7 is v6 with a held-out **validation set**: {SIZE} golden queries drawn at random (seed {SEED}, '
        f'prompts up to {MAX_PROMPT_TOKENS} tokens) moved from training to `validation.jsonl`. '
        f'{len(removed)} further training rows ({len(removed_golden)} golden, '
        f'{len(removed) - len(removed_golden)} silver) whose SQL or golden rewrite is a near copy of a '
        f'validation query or its rewrite (token-trigram Jaccard >= {THRESHOLD} after normalization) are '
        'removed from training and listed in `removed_for_validation_overlap.jsonl`. Use validation to '
        'choose models, checkpoints and settings; **never train on `validation.jsonl`, `test.jsonl` or '
        '`ood_test.jsonl`**. Train only on this split\'s `train.jsonl`, `golden.jsonl` and `silver.jsonl`: '
        'v6\'s golden set and the `golden_additions_*` evidence logs still contain the validation queries. '
        '`scripts/check_test_contamination.py --split v7` checks training against both the test set and '
        'validation.\n\n'
        f'**Test set: Effi-SQL removed.** The {len(test_removed)} Effi-SQL queries are SFT training data for '
        'the Ministral models (`benchmarks/MINISTRAL_SFT.md`), so v7\'s `test.jsonl` / `ood_test.jsonl` keep '
        f'only the other {len(test)} OOD queries (JOB, TPC-DS, DSB, TPC-H); `removed_from_test.jsonl` lists '
        'the removed ones. Results on v7\'s test set are not comparable with results on the 571-query test '
        'set of v4-v6; v6 keeps it. v6 remains frozen. Use v7 explicitly in training and evaluation code.'
        '\n\nThe v6 description follows.\n\n')
    readme = readme.replace('v6 is v5 without', intro + 'v6 is v5 without', 1)
    readme = readme.replace('The OOD test set has 571 queries from the held-out benchmark families.',
                            f'In v4-v6 the OOD test set has 571 queries from the held-out benchmark families '
                            f'(v7: {len(test)}, without Effi-SQL).', 1)
    counts = {'Training': len(tr), 'Golden training subset': len(g), 'Silver training subset': len(s),
              'Validation': len(validation), 'OOD test': len(test)}
    for label, n in counts.items():
        readme, k = re.subn(rf'^\| {re.escape(label)} \| \d+ \|$', f'| {label} | {n} |', readme, flags=re.M)
        assert k == 1, label
    readme = readme.replace('In v6, use v6 explicitly', 'In v7, use v7 explicitly')
    (DST / 'README.md').write_text(readme, encoding='utf-8', newline='\n')

    summary = json.loads((SRC / 'summary.json').read_text(encoding='utf-8'))
    summary['version'], summary['parent_version'] = 'v7', 'v6'
    summary['parent_summary_sha256'] = sha(SRC / 'summary.json')
    by_dataset = {}
    for r in tr:
        by_dataset[r['dataset']] = by_dataset.get(r['dataset'], 0) + 1
    summary['counts']['train'] = dict(sorted(by_dataset.items()))
    summary['totals']['train'] = len(tr)
    summary['totals']['validation'] = len(validation)
    by_dataset = {}
    for r in test:
        by_dataset[r['dataset']] = by_dataset.get(r['dataset'], 0) + 1
    summary['counts']['ood_test'] = dict(sorted(by_dataset.items()))
    summary['totals']['ood_test'] = summary['test_queries'] = summary['test_total'] = len(test)
    summary['test_definition'] += ' v7: Effi-SQL removed (SFT training data); see removed_from_test.jsonl.'
    summary['test_exclusions'] = {'datasets': TEST_EXCLUDED, 'removed': len(test_removed),
                                  'evidence_file': 'removed_from_test.jsonl'}
    summary['total_queries'] = len(tr) + len(validation) + len(test)
    summary['golden_count'], summary['silver_count'] = len(g), len(s)
    summary['validation'] = {
        'source': 'v6 golden.jsonl', 'size': SIZE, 'seed': SEED, 'max_prompt_tokens': MAX_PROMPT_TOKENS,
        'eligible': len(eligible), 'indices_file': 'validation.indices.json',
        'overlap_removed_indices': sorted(removed), 'overlap_removed_golden_indices': removed_golden,
        'overlap_rule': f'token-trigram Jaccard >= {THRESHOLD} between any training SQL or golden rewrite and '
                        'any validation SQL or rewrite (alias/quote/case-normalized, literals masked)',
        'evidence_file': 'removed_for_validation_overlap.jsonl',
        'built_utc': datetime.now(timezone.utc).isoformat(),
    }
    summary['v7_definition'] = (f'v6 with {SIZE} golden queries held out as validation and training rows that '
                                'nearly copy them removed; the OOD test set without Effi-SQL (SFT training data).')
    files = sorted(p.name for p in DST.iterdir() if p.is_file() and p.name != 'summary.json')
    summary['manifest_sha256'] = {name: sha(DST / name) for name in files}
    write_json(DST / 'summary.json', summary)
    print(f'v7: train {len(tr)}, golden {len(g)}, silver {len(s)}, validation {len(validation)}, '
          f'removed for overlap {len(removed)} (golden {len(removed_golden)}), '
          f'test {len(test)} (removed {len(test_removed)} Effi-SQL)')


if __name__ == '__main__':
    main()
