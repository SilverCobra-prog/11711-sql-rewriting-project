"""Move silver rows with a qualified manual rewrite into golden, in place.

Reads the shared attempt journal (benchmarks/manual_passes/attempts.jsonl,
written by record_manual_rewrite.py / manual_pass_worker.py), takes each query's
first qualified attempt, skips queries already in golden from an earlier merge,
and updates golden/silver (.jsonl and .indices.json), README counts and
summary.json (counts, manifest checksums and an evidence entry). Attempts not
recorded by an earlier merge are copied next to the split as
golden_additions_<source>.jsonl. Files are written byte-exact with LF endings.

    python scripts/merge_manual_promotions.py --source <label, e.g. claude-code-manual-2026-12-07>
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

SILVER_ONLY = ('rewrite_status', 'candidate_attempts', 'latest_manual_pass',
               'latest_review_decision', 'latest_measurement_status', 'reason')


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def dump_jsonl(rows):
    return ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows)


def write(path, text):
    # Byte-exact LF endings on every platform (write_text would emit CRLF on Windows).
    path.write_bytes(text.encode('utf-8'))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--journal', type=Path,
                        default=Path(__file__).resolve().parents[1] / 'benchmarks/manual_passes/attempts.jsonl')
    parser.add_argument('--split', type=Path,
                        default=Path(__file__).resolve().parents[1] / 'benchmarks/splits/v6')
    parser.add_argument('--source', required=True, help='Label recorded in summary.json for this addition')
    parser.add_argument('--threshold', type=float, default=1.1)
    args = parser.parse_args()

    attempts = read_jsonl(args.journal)
    golden = read_jsonl(args.split / 'golden.jsonl')
    silver = read_jsonl(args.split / 'silver.jsonl')
    golden_keys = list(golden[0].keys())
    silver_by_index = {r['query_index']: r for r in silver}

    winners = {}
    for a in sorted(attempts, key=lambda a: (a['query_index'], a['pass_number'])):
        m = a.get('measurement') or {}
        if m.get('status') != 'qualified' or a['query_index'] in winners:
            continue
        if not (m['paired_speedup'] > args.threshold and m['confirmation']['paired_speedup'] > args.threshold):
            raise ValueError(f'query {a["query_index"]}: marked qualified but below threshold')
        winners[a['query_index']] = a

    golden_indices = {r['query_index'] for r in golden}
    already = sorted(i for i in winners if i in golden_indices)
    if already:
        print(f'Skipping {len(already)} queries already in golden from an earlier merge')
        winners = {i: a for i, a in winners.items() if i not in golden_indices}
    missing = sorted(set(winners) - set(silver_by_index))
    if missing:
        raise ValueError(f'Qualified queries in neither silver nor golden: {missing}')
    if not winners:
        print('No qualified attempts; nothing to merge.')
        return

    for index, a in winners.items():
        row = silver_by_index[index]
        if a['input_sha256'] != row['input_sha256']:
            raise ValueError(f'query {index}: attempt was measured against different SQL')
        m = a['measurement']
        new = {k: v for k, v in row.items() if k not in SILVER_ONLY}
        new.update(original_sql=row['sql'], rewrite_sql=a['review']['candidate_sql'],
                   confirmed_speedup=m['paired_speedup'],
                   confirmation_speedup=m['confirmation']['paired_speedup'],
                   manual_pass=a['pass_number'], review_reasoning=a['review']['reasoning'],
                   review_sha256=m['review_sha256'],
                   qualification=f'equivalent on benchmark fixture and >{args.threshold}x in both timing rounds')
        if list(new.keys()) != golden_keys:
            raise ValueError(f'query {index}: golden schema mismatch: {list(new.keys())}')
        golden.append(new)

    golden.sort(key=lambda r: r['query_index'])
    silver = [r for r in silver if r['query_index'] not in winners]
    write((args.split / 'golden.jsonl'), dump_jsonl(golden))
    write((args.split / 'silver.jsonl'), dump_jsonl(silver))
    for name, rows in (('golden', golden), ('silver', silver)):
        write((args.split / f'{name}.indices.json'), 
            json.dumps([r['query_index'] for r in rows], indent=2) + '\n')

    evidence_name = f'golden_additions_{args.source}.jsonl'
    recorded = set()
    for earlier in args.split.glob('golden_additions_*.jsonl'):
        if earlier.name != evidence_name:
            recorded |= {(a['query_index'], a['pass_number']) for a in read_jsonl(earlier)}
    evidence = [a for a in sorted(attempts, key=lambda a: (a['query_index'], a['pass_number']))
                if (a['query_index'], a['pass_number']) not in recorded]
    touched = sorted({a['query_index'] for a in evidence})
    write((args.split / evidence_name), dump_jsonl(evidence))

    readme = args.split / 'README.md'
    text = readme.read_text(encoding='utf-8')
    text = re.sub(r'(\| Golden training subset \| )\d+( \|)', rf'\g<1>{len(golden)}\g<2>', text)
    text = re.sub(r'(\| Silver training subset \| )\d+( \|)', rf'\g<1>{len(silver)}\g<2>', text)
    note_marker = '<!-- golden additions -->'
    if note_marker not in text:
        text = text.rstrip('\n') + f'\n\n{note_marker}\n## Golden additions after the initial build\n'
    text = text.rstrip('\n') + (
        f'\n\n- `{args.source}`: {len(winners)} silver rows promoted to golden '
        f'(query_index {", ".join(map(str, sorted(winners)))}). Rewrites were written by hand and '
        'checked with the same rule: exact result equivalence on the benchmark fixture and paired '
        f'speedups above {args.threshold}x in two independent timing rounds, at most three tries per '
        f'query. Every attempt, including failed ones, is in `{evidence_name}`.\n')
    write(readme, text)

    summary_path = args.split / 'summary.json'
    summary = json.loads(summary_path.read_text(encoding='utf-8'))
    summary['golden_count'] = len(golden)
    summary['silver_count'] = len(silver)
    summary.setdefault('golden_additions', []).append({
        'source': args.source,
        'added_utc': datetime.now(timezone.utc).isoformat(),
        'promoted_indices': sorted(winners),
        'queries_attempted': len(touched),
        'attempts': len(evidence),
        'evidence_file': evidence_name,
        'rule': f'Exact result equivalence on the benchmark fixture; paired speedup > {args.threshold}x '
                'in a first and a confirmation timing round (5 alternating executions each, medians, '
                'separate worker processes); at most three tries per query; originals that do not '
                'reproduce their own output were skipped before any try.',
        'measurement_note': 'Measured with scripts/record_manual_rewrite.py on a different machine than '
                            'the initial golden build; speedups are not directly comparable across machines.',
    })
    manifest = summary.get('manifest_sha256', {})
    for name in ('golden.jsonl', 'silver.jsonl', 'golden.indices.json', 'silver.indices.json',
                 'README.md', evidence_name):
        manifest[name] = sha256(args.split / name)
    summary['manifest_sha256'] = dict(sorted(manifest.items()))
    write(summary_path, json.dumps(summary, indent=2) + '\n')

    train = {r['query_index'] for r in read_jsonl(args.split / 'train.jsonl')}
    if {r['query_index'] for r in golden} | {r['query_index'] for r in silver} != train or \
            {r['query_index'] for r in golden} & {r['query_index'] for r in silver}:
        raise ValueError('golden and silver no longer partition train')
    print(f'Promoted {len(winners)} rows: golden {len(golden)}, silver {len(silver)}')


if __name__ == '__main__':
    main()
