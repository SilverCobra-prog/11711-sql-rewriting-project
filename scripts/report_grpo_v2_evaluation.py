"""Summarize completed local GRPO v2 timings, correctness and changed SQL."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re

from summarize_rewrite_timings import timing_row, summarize

# Preserve quoted identifiers and literals; ignore comments, whitespace, keyword
# case and trailing semicolons. This detects textual copies, not semantic equality.
TOKEN = re.compile(r"--[^\r\n]*|/\*[\s\S]*?\*/|'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|[A-Za-z_][A-Za-z_0-9$]*|[^\s]", re.S)


def normalized(sql):
    tokens = []
    for match in TOKEN.finditer(sql or ''):
        value = match.group()
        if value.startswith(('--', '/*')):
            continue
        tokens.append(value if value.startswith(('\"', "'")) else value.lower())
    while tokens and tokens[-1] == ';':
        tokens.pop()
    return tokens


def report(rows):
    measured = [timing_row(r) for r in rows]
    changed, copies, missing = [], [], []
    for raw, timing in zip(rows, measured):
        if raw.get('generation_status') != 'generated':
            missing.append(timing)
        elif normalized(raw['input_sql']) == normalized(raw['rewritten_sql']):
            copies.append(timing)
        else:
            changed.append(timing)
    copy_indices = {r['query_index'] for r in copies}
    fallback_baseline = fallback_rewrite = copy_neutral_rewrite = 0.0
    fallback_count = 0
    qualified = {r['query_index']: r for r in measured if r['correctness_qualified']}
    for row in rows:
        if row['baseline_status'] != 'ok': continue
        try: base = float(row['baseline_execution_ms'])
        except (ValueError, TypeError): continue
        if not math.isfinite(base) or base <= 0: continue
        fallback_count += 1; fallback_baseline += base
        good = qualified.get(row['query_index'])
        fallback_rewrite += float(good['rewritten_execution_ms']) if good else base
        copy_neutral_rewrite += float(good['rewritten_execution_ms']) if good and row['query_index'] not in copy_indices else base
    return {
        'cases': len(rows),
        'execution_statuses': dict(Counter(r['rewritten_status'] for r in rows)),
        'baseline_statuses': dict(Counter(r['baseline_status'] for r in rows)),
        'equivalence_statuses': dict(Counter(r['equivalence_status'] for r in rows)),
        'equivalence_methods': dict(Counter(r.get('equivalence_method','not_checked') for r in rows)),
        'equivalence_scopes': dict(Counter(r.get('equivalence_scope','') for r in rows)),
        'verified_pairs': summarize(measured),
        'textual_copy_cases': len(copies), 'changed_sql_cases': len(changed),
        'no_generated_sql_cases': len(missing),
        'verified_copies': summarize(copies), 'verified_changed_sql': summarize(changed),
        'by_dataset': {name: summarize([r for r in measured if r['dataset'] == name])
                       for name in sorted({r['dataset'] for r in measured})},
        'by_split': {name: summarize([r for r in measured if r['split'] == name])
                     for name in sorted({r['split'] for r in measured})},
        'hypothetical_original_fallback': {
            'cases_with_successful_original': fallback_count,
            'baseline_total_ms': fallback_baseline, 'policy_total_ms': fallback_rewrite,
            'ratio_of_total_times': fallback_baseline / fallback_rewrite if fallback_rewrite else None,
            'note': 'Calculated policy: retain original for every failed/unverified/inequivalent rewrite. Excludes verification and generation overhead; not an independently timed deployment.'},
        'hypothetical_copy_neutral_original_fallback': {
            'cases_with_successful_original': fallback_count,
            'baseline_total_ms': fallback_baseline, 'policy_total_ms': copy_neutral_rewrite,
            'ratio_of_total_times': fallback_baseline / copy_neutral_rewrite if copy_neutral_rewrite else None,
            'note': 'Calculated policy: use measured time only for verified changed SQL; copies and failed/unverified rewrites retain original time. Removes apparent gains/losses from rerunning unchanged text. Not a separately measured deployment.'},
        'scope': 'Single observed timings against stored original baselines on the same Mac. Equivalence uses exact SQL identity proofs or loaded-data execution comparison. Textual copy detection is not a plan or semantic-equivalence test.'}


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=root / 'benchmarks/qwen35_9b_colab_grpo3_v2_rewrites.csv')
    parser.add_argument('--output', type=Path, default=root / 'benchmarks/qwen35_9b_colab_grpo3_v2_evaluation.summary.json')
    args = parser.parse_args(); csv.field_size_limit(2**31 - 1)
    status_path = args.input.with_name(args.input.stem.removesuffix('_rewrites') + '_benchmark.status.json')
    if not status_path.exists() or json.loads(status_path.read_text()).get('status') != 'complete':
        raise ValueError('The complete benchmark/equivalence receipt is required')
    with args.input.open(newline='') as source: rows = list(csv.DictReader(source))
    if len(rows) != 1121 or len({r['query_index'] for r in rows}) != 1121:
        raise ValueError('Expected all 1121 unique test cases')
    if any(r.get('equivalence_status') in (None, '', 'not_checked') for r in rows):
        raise ValueError('Equivalence stage is incomplete')
    result = report(rows)
    paired_path = args.input.with_name(args.input.stem.removesuffix('_rewrites') + '_paired_changed_native.summary.json')
    if paired_path.exists():
        paired = json.loads(paired_path.read_text())
        if paired['source_sha256'] != hashlib.sha256(args.input.read_bytes()).hexdigest():
            raise ValueError('Paired measurements belong to a different source CSV')
        result['paired_changed_native'] = paired
    result.update(source_csv_sha256=hashlib.sha256(args.input.read_bytes()).hexdigest(),
                  source_archive_sha256='753807dd852b33f0501ff1be33b594c4fbdad0d83282610bd2f86930b5eb9c54')
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: result[k] for k in ['cases', 'execution_statuses', 'equivalence_statuses', 'verified_pairs',
                                          'changed_sql_cases', 'textual_copy_cases', 'verified_changed_sql']}, indent=2))


if __name__ == '__main__': main()
