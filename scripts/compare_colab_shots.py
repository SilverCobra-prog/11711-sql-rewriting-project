"""Pair frozen test cases, including failures, for zero-shot versus three-shot or GRPO."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics

BASE = Path(__file__).resolve().parents[1] / 'benchmarks'


def comparison(zero, few, label='three_shot'):
    if zero.keys() != few.keys():
        raise ValueError('Experiment populations differ')
    paired = []
    for index in sorted(zero):
        a, b = zero[index], few[index]
        if hashlib.sha256(a['input_sql'].encode()).digest() != hashlib.sha256(b['input_sql'].encode()).digest():
            raise ValueError('Frozen input SQL differs')
        row = {'query_index': index, 'dataset': b['dataset'], 'query_id': b['query_id'],
            'split': b['split']}
        for name, source in [('zero_shot', a), (label, b)]:
            for field in ('generation_status', 'rewritten_status', 'equivalence_status',
                          'baseline_execution_ms', 'rewritten_execution_ms', 'error'):
                row[name + '_' + field] = source.get(field, '')
        valid = all(r.get('rewritten_status') == 'ok' and r.get('equivalence_status') == 'equivalent'
                    for r in (a, b))
        try:
            av, bv = float(a['rewritten_execution_ms']), float(b['rewritten_execution_ms'])
            valid = valid and all(math.isfinite(v) and v > 0 for v in (av, bv))
        except (KeyError, TypeError, ValueError):
            valid = False
        row['both_equivalent_with_valid_timing'] = valid
        row[f'speedup_{label}_over_zero_shot'] = av / bv if valid else ''
        paired.append(row)
    ratios = [r[f'speedup_{label}_over_zero_shot'] for r in paired
              if r['both_equivalent_with_valid_timing']]
    summary = {'test_cases': len(paired), 'both_equivalent_timing_pairs': len(ratios),
        f'{label}_faster_pairs': sum(r > 1 for r in ratios),
        f'{label}_slower_pairs': sum(r < 1 for r in ratios),
        f'geometric_mean_speedup_{label}_over_zero_shot':
            math.exp(statistics.mean(math.log(r) for r in ratios)) if ratios else None,
        f'median_speedup_{label}_over_zero_shot': statistics.median(ratios) if ratios else None,
        'note': f'Speedup >1 favors {label.replace("_", "-")}. Timing summary includes only pairs verified equivalent '
                'to the original on loaded data. All cases, including failures, remain in the paired CSV. '
                'Measurements are separate runs and do not establish statistical significance.'}
    for name, source in [('zero_shot', zero), (label, few)]:
        summary[name] = {field: dict(Counter(r.get(field, '') for r in source.values()))
            for field in ('generation_status', 'rewritten_status', 'equivalence_status')}
    return paired, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--grpo', action='store_true', help='Compare the GRPO run instead of three-shot')
    args = parser.parse_args()
    if args.grpo:
        from grpo_common import ARTIFACT_PREFIX as prefix
        label = prefix.removeprefix('qwen35_9b_colab_')
    else:
        label, prefix = 'three_shot', 'qwen35_9b_colab_three_shot'
    csv.field_size_limit(2**31 - 1)
    def read(name):
        with (BASE / name).open(newline='') as source:
            rows = list(csv.DictReader(source))
        if len(rows) != 1121 or len({r['query_index'] for r in rows}) != 1121:
            raise ValueError('Expected all frozen test cases exactly once')
        return {int(r['query_index']): r for r in rows}
    paired, summary = comparison(read('qwen35_9b_colab_nf4_zero_shot.csv'),
        read(prefix + '_rewrites.csv'), label)
    path = BASE / (prefix + '_vs_zero_shot.csv')
    with path.open('w', newline='') as target:
        writer = csv.DictWriter(target, fieldnames=list(paired[0]))
        writer.writeheader()
        writer.writerows(paired)
    path.with_suffix('.summary.json').write_text(json.dumps(summary, indent=2) + '\n')


if __name__ == '__main__':
    main()
