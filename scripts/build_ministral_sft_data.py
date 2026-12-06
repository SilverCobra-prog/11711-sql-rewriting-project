"""Build the Ministral Effi-SQL SFT training and evaluation files.

Training target per Effi-SQL query, in order of preference:
  1. Effi-SQL's own optimized reference, if it is exactly result-equivalent to the
     original on DuckDB (benchmarks/sft/effi_sql_references_duckdb.jsonl);
  2. otherwise a hand-written DuckDB translation of that reference, if it passed the
     same check (benchmarks/sft/effi_sql_duckdb_translations.jsonl);
  3. otherwise the query has no target and is left out of training.
Targets measured clearly slower than the original (paired speedup below
--min-speedup, default 1/1.1) are also left out: SFT should not teach slowdowns.

Outputs (benchmarks/sft/ministral_effi/):
  train_effi_all.jsonl       every query with a target            (experiment sftall)
  train_effi150.jsonl        150 of them, seeded random           (experiment sft150)
  eval_test271.jsonl         OOD test queries outside Effi-SQL    (all experiments)
  eval_effi_all.jsonl        all 300 Effi-SQL originals           (base)
  eval_effi_heldout150.jsonl the 150 Effi-SQL originals not in train_effi150 (sft150)
  eval_golden_val100.jsonl   validation: split v7's validation.jsonl (100 held-out golden queries),
                             used to choose between adapters without touching the test set
  manifest.json              counts, policy and SHA-256 of every file

    python scripts/build_ministral_sft_data.py
"""
import argparse
import json
import random
from pathlib import Path

import ministral_sft_common as common

EQUIVALENT = {'qualified', 'below_threshold', 'not_confirmed', 'confirmation_error'}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--split', default='v6')
    parser.add_argument('--seed', type=int, default=11711)
    parser.add_argument('--train-small', type=int, default=150)
    parser.add_argument('--min-speedup', type=float, default=1 / 1.1)
    args = parser.parse_args()

    split = common.ROOT / 'benchmarks/splits' / args.split
    test = sorted(common.read_jsonl(split / 'ood_test.jsonl'), key=lambda r: r['query_index'])
    effi = [r for r in test if r['dataset'] == 'effi_sql']
    others = [r for r in test if r['dataset'] != 'effi_sql']
    sft = common.ROOT / 'benchmarks/sft'
    references = {r['query_index']: r for r in common.read_jsonl(sft / 'effi_sql_references_duckdb.jsonl')}
    translations_path = sft / 'effi_sql_duckdb_translations.jsonl'
    translations = {}
    if translations_path.exists():
        for r in common.read_jsonl(translations_path):   # last verified attempt per query wins
            translations[r['query_index']] = r
    missing = [r['query_index'] for r in effi if r['query_index'] not in references]
    if missing:
        raise SystemExit(f'{len(missing)} Effi-SQL references not yet checked on DuckDB, e.g. {missing[:5]}')

    pool, excluded = [], {}
    for r in effi:
        ref, chosen = references[r['query_index']], None
        if ref['input_sha256'] != r['input_sha256']:
            raise SystemExit(f'query {r["query_index"]}: reference check used different original SQL')
        for source, item, sql_field in (('effi_reference', ref, 'reference_sql'),
                                        ('duckdb_translation', translations.get(r['query_index']), 'target_sql')):
            m = (item or {}).get('measurement') or {}
            if m.get('status') in EQUIVALENT and m.get('paired_speedup'):
                chosen = (source, item[sql_field], m)
                break
        if chosen is None:
            last = (translations.get(r['query_index']) or ref)['measurement']['status']
            excluded[r['query_index']] = 'no DuckDB-equivalent target (' + last + ')'
            continue
        source, target, m = chosen
        if m['paired_speedup'] < args.min_speedup:
            excluded[r['query_index']] = f'target slower on DuckDB ({m["paired_speedup"]:.2f}x)'
            continue
        pool.append({'query_index': r['query_index'], 'query_id': r['query_id'], 'schema': r['schema'],
                     'input_sha256': r['input_sha256'], 'original_sql': r['sql'], 'target_sql': target,
                     'target_source': source, 'paired_speedup': m['paired_speedup'],
                     'confirmation_speedup': (m.get('confirmation') or {}).get('paired_speedup'),
                     'qualified_over_1.1x': m['status'] == 'qualified'})
    if len(pool) < args.train_small:
        raise SystemExit(f'Only {len(pool)} Effi-SQL targets; cannot draw {args.train_small}')
    small = sorted(random.Random(args.seed).sample(pool, args.train_small), key=lambda r: r['query_index'])
    small_ids = {r['query_index'] for r in small}
    eval_row = lambda r: {k: r[k] for k in ('query_index', 'dataset', 'query_id', 'schema', 'input_sha256', 'sql')}

    out = common.DATA_DIR
    files = {
        'train_effi_all.jsonl': pool,
        'train_effi150.jsonl': small,
        'eval_test271.jsonl': [eval_row(r) for r in others],
        'eval_effi_all.jsonl': [eval_row(r) for r in effi],
        'eval_effi_heldout150.jsonl': [eval_row(r) for r in effi if r['query_index'] not in small_ids],
    }
    validation = common.ROOT / 'benchmarks/splits/v7/validation.jsonl'   # v7 = v6 + held-out validation
    if validation.exists():
        files['eval_golden_val100.jsonl'] = [eval_row(r) for r in common.read_jsonl(validation)]
    for name, rows in files.items():
        common.write_jsonl(out / name, rows)
    assert len(files['eval_effi_heldout150.jsonl']) == len(effi) - args.train_small
    sources = {}
    for r in pool:
        sources[r['target_source']] = sources.get(r['target_source'], 0) + 1
    manifest = {
        'split': args.split, 'seed': args.seed, 'min_speedup': args.min_speedup,
        'counts': {name: len(rows) for name, rows in files.items()},
        'target_sources': sources, 'qualified_targets': sum(r['qualified_over_1.1x'] for r in pool),
        'excluded': {str(k): v for k, v in sorted(excluded.items())},
        'files': {name: common.sha256_file(out / name) for name in files},
    }
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8', newline='\n')
    print(json.dumps({k: manifest[k] for k in ('counts', 'target_sources', 'qualified_targets')}, indent=2),
          f'\nexcluded {len(excluded)}')


if __name__ == '__main__':
    main()
