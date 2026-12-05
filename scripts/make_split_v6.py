"""Build dataset split v6: v5 without training rows that duplicate a test query.

scripts/check_test_contamination.py found 13 training rows that are a test query
under another spelling or a close variant of one (none were caught by the split's
family fingerprint, which keeps alias names):

- DuckDB's imdb benchmark copies JOB 15a-15d with one alias renamed ("at" -> at_);
  two of these (106, 6439) were golden.
- Nine silver rows are TPC-H Q1 with a changed date filter, renamed columns, a
  dropped aggregate, an added join or AVG written as SUM/COUNT (test query 6363).

v6 removes them from train, golden/silver, execution tasks and prompt token
counts, records them in removed_for_test_contamination.jsonl, and leaves every
other file (including the OOD test set) byte-identical to v5.

    python scripts/make_split_v6.py && python scripts/check_test_contamination.py --split v6
"""
import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC, DST = ROOT / 'benchmarks/splits/v5', ROOT / 'benchmarks/splits/v6'

# training query_index -> (matching test query_index, finding)
REMOVED = {
    104: (1155, 'DuckDB imdb/15a = JOB 15a with alias "at" renamed to at_'),
    105: (1157, 'DuckDB imdb/15c = JOB 15c with alias "at" renamed to at_'),
    106: (1158, 'DuckDB imdb/15d = JOB 15d with alias "at" renamed to at_'),
    6439: (1156, 'DuckDB imdb/15b = JOB 15b with alias "at" renamed to at_'),
    5281: (6363, 'TPC-H Q1 with a different ship-date literal'),
    6442: (6363, 'TPC-H Q1 with an added join to orders'),
    478: (6363, 'TPC-H Q1 with AVG written as SUM/COUNT'),
    5083: (6363, 'TPC-H Q1 with a one-year ship-date range'),
    5175: (6363, 'TPC-H Q1 with a one-year ship-date range'),
    5244: (6363, 'TPC-H Q1 with a one-year ship-date range'),
    5314: (6363, 'TPC-H Q1 with a one-year ship-date range'),
    5037: (6363, 'TPC-H Q1 with a one-year ship-date range and without the AVG columns'),
    5057: (6363, 'TPC-H Q1 with a one-year ship-date range, renamed and dropped aggregates'),
}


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


def filter_jsonl(name):
    """Drop removed rows by rewriting only the kept lines, so their bytes stay identical to v5."""
    lines = (SRC / name).read_text(encoding='utf-8').splitlines(keepends=True)
    kept = [line for line in lines if not line.strip() or json.loads(line)['query_index'] not in REMOVED]
    (DST / name).write_text(''.join(kept), encoding='utf-8', newline='')
    return len(lines) - len(kept)


def main():
    if DST.exists():
        raise SystemExit(f'{DST} exists; delete it to rebuild')
    shutil.copytree(SRC, DST)

    train = {r['query_index']: r for r in read_jsonl(SRC / 'train.jsonl')}
    golden = {r['query_index'] for r in read_jsonl(SRC / 'golden.jsonl')}
    test = {r['query_index']: r for r in read_jsonl(SRC / 'ood_test.jsonl')}
    assert set(REMOVED) <= set(train), 'every removed row must be a v5 training row'

    dropped = {name: filter_jsonl(name) for name in
               ('train.jsonl', 'golden.jsonl', 'silver.jsonl', 'execution_tasks.jsonl', 'prompt_token_counts.jsonl')}
    assert dropped['train.jsonl'] == dropped['execution_tasks.jsonl'] == dropped['prompt_token_counts.jsonl'] == len(REMOVED)
    assert dropped['golden.jsonl'] + dropped['silver.jsonl'] == len(REMOVED)
    for name in ('train', 'golden', 'silver'):
        write_json(DST / f'{name}.indices.json',
                   [i for i in json.loads((SRC / f'{name}.indices.json').read_text()) if i not in REMOVED])

    write_jsonl(DST / 'removed_for_test_contamination.jsonl', [{
        'query_index': i, 'dataset': train[i]['dataset'], 'query_id': train[i]['query_id'],
        'v5_subset': 'golden' if i in golden else 'silver', 'input_sha256': train[i]['input_sha256'],
        'matching_test_query_index': t, 'matching_test_dataset': test[t]['dataset'],
        'matching_test_query_id': test[t]['query_id'], 'reason': reason,
    } for i, (t, reason) in sorted(REMOVED.items())])

    # Partition checks.
    tr = read_jsonl(DST / 'train.jsonl')
    g, s = read_jsonl(DST / 'golden.jsonl'), read_jsonl(DST / 'silver.jsonl')
    ti, gi, si = ({r['query_index'] for r in rows} for rows in (tr, g, s))
    assert gi.isdisjoint(si) and gi | si == ti and not ti & set(REMOVED)
    assert ti.isdisjoint(test)

    removed_golden = sorted(i for i in REMOVED if i in golden)
    readme = (DST / 'README.md').read_text(encoding='utf-8')
    readme = readme.replace('# Dataset split v5\n', '# Dataset split v6\n', 1)
    intro = (
        f'v6 is v5 without {len(REMOVED)} training rows that duplicate a test query under another '
        f'spelling or are close variants of one ({len(removed_golden)} golden, '
        f'{len(REMOVED) - len(removed_golden)} silver). DuckDB\'s imdb benchmark copies JOB 15a-15d with '
        'one alias renamed, and nine SQLStorm/DuckDB rows are variants of TPC-H Q1; the family '
        'fingerprint keeps alias names, so it missed them. Each is listed with its matching test query '
        'in `removed_for_test_contamination.jsonl`. `scripts/check_test_contamination.py --split v6` '
        'compares every training query and golden rewrite with the test set after normalizing '
        'aliases, quoting, case and literals, and by token-trigram similarity, and finds no match. '
        'The OOD test set and all other files are unchanged from v5; v5 remains frozen. Use v6 explicitly '
        'in training and evaluation code.\n\nThe v5 description follows.\n\n')
    readme = readme.replace('v5 is v4 with', intro + 'v5 is v4 with', 1)
    counts = {'Training': len(tr), 'Golden training subset': len(g), 'Silver training subset': len(s)}
    for label, n in counts.items():
        readme, k = re.subn(rf'^\| {re.escape(label)} \| \d+ \|$', f'| {label} | {n} |', readme, flags=re.M)
        assert k == 1, label
    readme = readme.replace('In v5, use v5 explicitly', 'In v6, use v6 explicitly')
    (DST / 'README.md').write_text(readme, encoding='utf-8', newline='\n')

    summary = json.loads((SRC / 'summary.json').read_text(encoding='utf-8'))
    summary['version'], summary['parent_version'] = 'v6', 'v5'
    summary['parent_summary_sha256'] = sha(SRC / 'summary.json')
    by_dataset = {}
    for r in tr:
        by_dataset[r['dataset']] = by_dataset.get(r['dataset'], 0) + 1
    summary['counts']['train'] = dict(sorted(by_dataset.items()))
    summary['totals']['train'] = len(tr)
    summary['total_queries'] = len(tr) + summary['test_queries']
    summary['golden_count'], summary['silver_count'] = len(g), len(s)
    summary['test_contamination'] = {
        'removed_indices': sorted(REMOVED), 'removed_golden_indices': removed_golden,
        'evidence_file': 'removed_for_test_contamination.jsonl',
        'check': 'scripts/check_test_contamination.py (ids, hashes, family, alias/quote/case-normalized SQL, '
                 'literal-masked SQL, token-trigram Jaccard >= 0.4) over training SQL and golden rewrites',
        'result_after_removal': 'no findings',
        'built_utc': datetime.now(timezone.utc).isoformat(),
    }
    summary['v6_definition'] = ('v5 without training rows that duplicate or closely vary a test query; '
                                'all other files identical to v5.')
    files = sorted(p.name for p in DST.iterdir() if p.is_file() and p.name != 'summary.json')
    summary['manifest_sha256'] = {name: sha(DST / name) for name in files}
    write_json(DST / 'summary.json', summary)
    print(f'v6: train {len(tr)}, golden {len(g)}, silver {len(s)}, removed {sorted(REMOVED)} '
          f'(golden {removed_golden})')


if __name__ == '__main__':
    main()
