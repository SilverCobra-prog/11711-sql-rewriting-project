"""Update the v8 baseline report and summaries from the evaluation journals."""
import json
from pathlib import Path
import statistics

from evaluate_ministral_sft import EQUIVALENT, summarize
from manual_pass_harness import read_jsonl

DIRECTORY = Path(__file__).resolve().parents[1] / 'benchmarks/rule_baselines/v8'
TEST_SIZE = 271
START = '<!-- results:start -->'
END = '<!-- results:end -->'


def load_summary(directory):
    """Only report metrics for complete runs on the OOD set."""
    path = directory / 'evaluation.jsonl'
    records = read_jsonl(path) if path.exists() else []
    if any(row['eval_set'] != 'ood_test' for row in records):
        raise ValueError(f'Unexpected evaluation split in {path}')
    if len({row['query_index'] for row in records}) != len(records):
        raise ValueError(f'Duplicate results in {path}')
    if len(records) != TEST_SIZE:
        return len(records), None

    summary = summarize(records)
    stats = summary['ood_test']
    speeds = [
        row['paired_speedup'] for row in records
        if row['status'] in EQUIVALENT and row.get('paired_speedup')
    ]
    stats['median_paired_speedup_equivalent_changed'] = statistics.median(speeds) if speeds else None
    (directory / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    return len(records), stats


def speedup(value):
    return f'{value:.4f}×' if value is not None else '—'


def results():
    table = [
        '| Baseline | Evaluated | Verified changes timed | >1.1× twice | '
        'Geomean (verified changes) | Geomean (all queries) |',
        '|---|---:|---:|---:|---:|---:|',
    ]
    details = []
    for name, label in [('calcite', 'Calcite'), ('learned', 'LearnedRewrite'),
                        ('llmr2', 'LLM-R²'), ('rbot', 'R-Bot')]:
        directory = DIRECTORY / name
        count, stats = load_summary(directory)
        if stats is None:
            state = ' (stopped)' if (directory / 'stop.json').exists() else ''
            table.append(f'| {label} | {count}/{TEST_SIZE}{state} | — | — | — | — |')
            continue

        changed = speedup(stats['geomean_paired_speedup_equivalent_changed'])
        overall = speedup(stats['geomean_speedup_with_original_fallback'])
        table.append(
            f'| {label} | {count}/{TEST_SIZE} | {stats["equivalent_changed"]} | '
            f'{stats["qualified_over_1.1x_both_rounds"]} | {changed} | {overall} |'
        )
        counts = ', '.join(f'{n} `{key}`' for key, n in sorted(stats['status_counts'].items()))
        details.append(f'**{label}** — {counts}.')
    return '\n'.join(table) + '\n\n' + '\n\n'.join(details)


def main():
    report = DIRECTORY / 'README.md'
    before, body = report.read_text().split(START)
    _, after = body.split(END)
    report.write_text(f'{before}{START}\n\n{results()}\n\n{END}{after}')


if __name__ == '__main__':
    main()
