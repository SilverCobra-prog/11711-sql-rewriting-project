"""Check that no training (or SFT) query is a test query under another spelling.

The split's family fingerprint (create_dataset_splits.group_id) keeps identifier
names, so a test query copied with one alias renamed (JOB 15b with "at" -> at_ in
DuckDB's imdb benchmark) gets a different family and slips through. This check
compares every training row with every test row at increasing levels of
normalization and fails on any match:

  1. same query_index, (dataset, query_id), input/source SHA-256 or family;
  2. same SQL after removing comments, quoting, case and whitespace, and renaming
     every alias introduced with AS to a positional name (a0, a1, ...);
  3. as 2, with string and numeric literals masked;
  4. near-duplicates: Jaccard similarity of token 3-grams of (3) at or above
     --near-threshold (default 0.4; nothing but the removed rows came above 0.4 in v5).

It also checks golden rewrites (rewrite_sql) and any extra JSONL files given with
--also (for example an SFT sample, whose rows carry original_sql/rewrite_sql).

If the split has a validation.jsonl (v7+), the same checks run against the validation
queries' SQL and verified rewrites, with --validation-threshold (default 0.7: validation
is drawn from the training distribution, where SQLStorm templates share many 3-grams).

    python scripts/check_test_contamination.py --split v7
    python scripts/check_test_contamination.py --split v6 --also benchmarks/sft/x.jsonl
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKEN = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|\d+(?:\.\d+)?(?:e[+-]?\d+)?|[A-Za-z_][A-Za-z0-9_$]*|<=|>=|<>|!=|::|\|\||\S", re.I)
ALIAS_KEYWORDS = {'select', 'from', 'where', 'join', 'on', 'group', 'order', 'by', 'limit', 'union',
                  'with', 'as', 'and', 'or', 'not', 'left', 'right', 'inner', 'outer', 'full', 'cross',
                  'having', 'window', 'qualify', 'materialized', 'recursive', 'lateral', 'values'}


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def tokens(sql, mask_literals):
    sql = re.sub(r'--[^\n]*|/\*.*?\*/', ' ', sql, flags=re.S)
    out = []
    for tok in TOKEN.findall(sql):
        if tok.startswith("'"):
            out.append('?' if mask_literals else tok)
        elif tok[0].isdigit():
            out.append('?' if mask_literals else tok)
        elif tok.startswith('"'):
            out.append(tok[1:-1].replace('""', '"').lower())
        else:
            out.append(tok.lower())
    while out and out[-1] == ';':
        out.pop()
    # Rename aliases introduced with AS (tables, columns, CTE columns) by first appearance.
    names = {}
    for i, tok in enumerate(out[:-1]):
        nxt = out[i + 1]
        if tok == 'as' and re.fullmatch(r'[a-z_][a-z0-9_$]*', nxt) and nxt not in ALIAS_KEYWORDS and nxt not in names:
            names[nxt] = f'a{len(names)}'
    return [names.get(t, t) for t in out]


def shingles(toks, n=3):
    return {tuple(toks[i:i + n]) for i in range(max(1, len(toks) - n + 1))}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--split', default='v6')
    parser.add_argument('--also', type=Path, action='append', default=[],
                        help='extra JSONL to check (rows with sql, original_sql and/or rewrite_sql)')
    parser.add_argument('--near-threshold', type=float, default=0.4)
    parser.add_argument('--validation-threshold', type=float, default=0.7,
                        help='near-duplicate threshold against validation.jsonl (same distribution as training)')
    parser.add_argument('--report', type=Path, help='write every finding as JSONL here')
    args = parser.parse_args()

    split = ROOT / 'benchmarks/splits' / args.split
    train = read_jsonl(split / 'train.jsonl')
    golden = read_jsonl(split / 'golden.jsonl')
    test = read_jsonl(split / 'ood_test.jsonl')
    if sorted(r['query_index'] for r in read_jsonl(split / 'test.jsonl')) != sorted(r['query_index'] for r in test):
        raise SystemExit('test.jsonl and ood_test.jsonl differ; check both')

    # Every SQL text that training can expose: originals, golden rewrites, extra files.
    items = [(f'train:{r["query_index"]}', r, r['sql']) for r in train]
    items += [(f'golden-rewrite:{r["query_index"]}', r, r['rewrite_sql']) for r in golden]
    for path in args.also:
        for r in read_jsonl(path):
            for field in ('sql', 'original_sql', 'rewrite_sql'):
                if r.get(field):
                    items.append((f'{path.name}:{r.get("query_index")}:{field}', r, r[field]))
            for m in r.get('messages', []):
                text = m['content'] if isinstance(m['content'], str) else ''.join(c.get('text', '') for c in m['content'])
                found = re.search(r'<sql>\n(.*)\n</sql>', text, re.S)
                items.append((f'{path.name}:{r.get("query_index")}:{m["role"]}', r, found[1] if found else text))

    held_sets = [('test', [(r, r['sql']) for r in test], args.near_threshold)]
    validation = read_jsonl(split / 'validation.jsonl') if (split / 'validation.jsonl').exists() else []
    if validation:   # v7+: originals and verified rewrites of the held-out validation queries
        held_sets.append(('validation', [(r, r[f]) for r in validation for f in ('sql', 'rewrite_sql') if r.get(f)],
                          args.validation_threshold))

    findings = []
    for held_name, held, threshold in held_sets:
        rows = list({id(r): r for r, _ in held}.values())
        ids = {
            'query_index': {r['query_index'] for r in rows},
            'query_id': {(r['dataset'], r['query_id']) for r in rows},
            'input_sha256': {r['input_sha256'] for r in rows},
            'source_sha256': {r['source_sha256'] for r in rows},
            'leakage_group': {r['leakage_group'] for r in rows},
        }
        exact = {' '.join(tokens(sql, False)): r for r, sql in held}
        masked, held_sh = {}, []
        for r, sql in held:
            t = tokens(sql, True)
            masked[' '.join(t)] = r
            held_sh.append((r, shingles(t)))
        seen_rows = set()
        for label, row, sql in items:
            if id(row) not in seen_rows and row.get('query_index') is not None:
                seen_rows.add(id(row))
                for key, values in ids.items():
                    value = (row.get('dataset'), row.get('query_id')) if key == 'query_id' else row.get(key)
                    if value is not None and value in values:
                        findings.append({'held_out': held_name, 'item': label, 'check': key, 'value': str(value)})
            if (m := exact.get(' '.join(tokens(sql, False)))):
                findings.append({'held_out': held_name, 'item': label, 'check': 'same_sql_normalized',
                                 'held_query_index': m['query_index'], 'held_query_id': m['query_id']})
                continue
            t = tokens(sql, True)
            if (m := masked.get(' '.join(t))):
                findings.append({'held_out': held_name, 'item': label, 'check': 'same_sql_except_literals',
                                 'held_query_index': m['query_index'], 'held_query_id': m['query_id']})
                continue
            sh = shingles(t)
            best = max(((len(sh & s) / len(sh | s) if sh | s else 0.0, r) for r, s in held_sh), key=lambda p: p[0])
            if best[0] >= threshold:
                findings.append({'held_out': held_name, 'item': label, 'check': 'near_duplicate',
                                 'similarity': round(best[0], 3), 'held_query_index': best[1]['query_index'],
                                 'held_query_id': best[1]['query_id']})

    print(f'split {args.split}: {len(train)} training rows ({len(golden)} golden), {len(test)} test rows, '
          f'{len(validation)} validation rows, {len(items)} SQL texts checked; near-duplicate threshold '
          f'{args.near_threshold} (test), {args.validation_threshold} (validation)')
    if args.report:
        args.report.write_text(''.join(json.dumps(f) + '\n' for f in findings), encoding='utf-8')
    for f in findings:
        print('  FOUND', json.dumps(f))
    print('PASS: no training/SFT SQL matches a test' + (' or validation' if validation else '') + ' query'
          if not findings else f'FAIL: {len(findings)} findings')
    sys.exit(1 if findings else 0)


if __name__ == '__main__':
    main()
