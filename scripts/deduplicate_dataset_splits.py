"""Derive a family-deduplicated v2 from frozen v1, preserving split membership."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re


BASE = Path(__file__).resolve().parents[1] / 'benchmarks'
SPLITS = ('train', 'validation', 'id_test', 'ood_test')
DATASETS = {'sqlstorm', 'duckdb'}
# Frozen v1 family fingerprint, also checked against every stored row below.
TOKEN = re.compile(r"--[^\r\n]*|/\*[\s\S]*?\*/|'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|[A-Za-z_][A-Za-z_0-9$]*|[^\s]", re.S)


def group_id(sql):
    tokens = []
    for match in TOKEN.finditer(sql):
        token = match.group()
        if token.startswith(('--', '/*')):
            continue
        if token.startswith("'"):
            token = '<string>'
        elif re.fullmatch(r'(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?', token):
            token = '<number>'
        elif not token.startswith('"'):
            token = token.lower()
        tokens.append(token)
    return hashlib.sha256(json.dumps(tokens, separators=(',', ':')).encode()).hexdigest()


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_rows(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def deduplicate(partitions, external=()):
    """Keep the lowest stable index in each family; reject cross-split leakage."""
    output = {}
    removed = []
    memberships = {}
    indices = set()
    external_groups = {}
    for item in external:
        external_groups.setdefault(item['leakage_group'], []).append(item)
    for split in SPLITS:
        families = {}
        output[split] = []
        for row in sorted(partitions[split], key=lambda r: r['query_index']):
            index = row['query_index']
            if index in indices or row['split'] != split:
                raise ValueError('Duplicate query index or inconsistent split')
            indices.add(index)
            family = row['leakage_group']
            previous = memberships.setdefault(family, split)
            if previous != split:
                raise ValueError('Cross-split family leakage')
            if row['dataset'] in DATASETS and split != 'ood_test':
                if family in external_groups:
                    removed.append({
                        'query_index': index, 'dataset': row['dataset'], 'split': split,
                        'query_id': row['query_id'], 'leakage_group': family,
                        'input_sha256': row['input_sha256'],
                        'reason': 'overlap_with_other_dataset',
                        'matches': external_groups[family],
                    })
                    continue
                if family in families:
                    removed.append({
                        'query_index': index, 'dataset': row['dataset'], 'split': split,
                        'query_id': row['query_id'], 'leakage_group': family,
                        'retained_query_index': families[family]['query_index'],
                        'input_sha256': row['input_sha256'],
                        'reason': 'duplicate_query_family',
                    })
                    continue
                families[family] = row
            output[split].append(row)
    return output, removed


def other_dataset_families(source, partitions):
    """Check raw sources, reference solutions, and concrete OOD model inputs."""
    external = []
    for name in ('catalog.jsonl', 'catalog.excluded.jsonl'):
        for row in read_rows(BASE / name):
            if row['dataset'] in DATASETS:
                continue
            for field, hash_field in [('path', 'sha256'), ('reference_path', 'reference_sha256')]:
                if field not in row:
                    continue
                path = BASE / row[field]
                if checksum(path) != row[hash_field]:
                    raise ValueError('Other dataset source changed: ' + row[field])
                external.append({
                    'dataset': row['dataset'], 'query_index': row['query_index'],
                    'source_path': row[field], 'source_sha256': row[hash_field],
                    'kind': field, 'leakage_group': group_id(path.read_text()),
                })
    for rows in partitions.values():
        for row in rows:
            if group_id(row['sql']) != row['leakage_group']:
                raise ValueError('Stored family fingerprint differs')
            if row['dataset'] not in DATASETS:
                external.append({
                    'dataset': row['dataset'], 'query_index': row['query_index'],
                    'source_path': row['source_path'], 'kind': 'model_input',
                    'input_sha256': row['input_sha256'], 'leakage_group': row['leakage_group'],
                })
    return external


def build(source, output):
    source, output = source.resolve(), output.resolve()
    if output == source:
        raise ValueError('Output must differ from the frozen source directory')
    parent = json.loads((source / 'summary.json').read_text())
    for name, expected in parent['manifest_sha256'].items():
        if checksum(source / name) != expected:
            raise ValueError('Frozen source manifest changed: ' + name)
    original = {s: read_rows(source / (s + '.jsonl')) for s in SPLITS}
    external = other_dataset_families(source, original)
    partitions, removed = deduplicate(original, external)
    tests = sorted(partitions['id_test'] + partitions['ood_test'], key=lambda r: r['query_index'])
    selected = {r['query_index'] for rows in partitions.values() for r in rows}
    tasks = [r for r in read_rows(source / 'execution_tasks.jsonl') if r['query_index'] in selected]
    if len(tasks) != len(selected) or {r['query_index'] for r in tasks} != selected:
        raise ValueError('Execution tasks do not match retained queries')
    manifests = {s + '.jsonl': rows for s, rows in partitions.items()}
    manifests.update({'test.jsonl': tests, 'execution_tasks.jsonl': tasks,
                      'removed_duplicates.jsonl': removed, 'other_dataset_families.jsonl': external})
    contents = {name: ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
                for name, rows in manifests.items()}
    for split, rows in {**partitions, 'test': tests}.items():
        contents[split + '.indices.json'] = json.dumps([r['query_index'] for r in rows], indent=2) + '\n'
    summary = {
        'version': 'v2', 'seed': parent['seed'],
        'parent_summary_sha256': checksum(source / 'summary.json'),
        'source_catalog_sha256': parent['source_catalog_sha256'],
        'source_lock_sha256': parent['source_lock_sha256'],
        'grouping': parent['grouping'],
        'deduplication': 'Remove families present in other catalog datasets (including excluded datasets and reference solutions); then keep one lowest-query-index representative per family across SQLStorm and DuckDB in train, validation and ID test. Preserve split membership and OOD.',
        'total_queries': len(selected), 'test_queries': len(tests),
        'counts': {s: dict(Counter(r['dataset'] for r in rows)) for s, rows in partitions.items()},
        'totals': {s: len(rows) for s, rows in partitions.items()},
        'removed_counts': {s: dict(Counter(r['dataset'] for r in removed if r['split'] == s)) for s in SPLITS},
        'removed_total': len(removed), 'group_leakage_count': 0,
        'removed_by_reason': dict(Counter(r['reason'] for r in removed)),
        'other_dataset_overlap_count': 0,
        'other_datasets_checked': sorted({r['dataset'] for r in external}),
        'excluded_indices': parent['excluded_indices'],
        'musicbrainz_included': False,
        'effi_sql_reference_examples_in_prompt': False,
        'ood_scope': parent['ood_scope'],
        'runner_sha256': checksum(Path(__file__)),
        'manifest_sha256': {name: hashlib.sha256(content.encode()).hexdigest()
                            for name, content in sorted(contents.items())},
    }
    contents['summary.json'] = json.dumps(summary, indent=2) + '\n'
    # A changed derivation needs a fresh version, just like the original frozen split.
    for name, content in contents.items():
        if (output / name).exists() and (output / name).read_text() != content:
            raise ValueError('Output already contains different data: ' + name)
    output.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        (output / name).write_text(content)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=BASE / 'splits/v1')
    parser.add_argument('--output', type=Path, default=BASE / 'splits/v2')
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output), indent=2))


if __name__ == '__main__':
    main()
