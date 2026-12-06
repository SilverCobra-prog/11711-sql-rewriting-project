"""Regenerate the human-readable report from complete, query-level run journals."""
import json
from pathlib import Path
import statistics

from evaluate_ministral_sft import summarize
from manual_pass_harness import read_jsonl

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / 'benchmarks/rule_baselines/v8'


def main():
    lines = ['# Rule-based rewrite baselines — frozen v8', '',
             'Test set: **271 OOD** (DSB 37, JOB 113, TPC-DS 99, TPC-H 22). '
             'The ID test set is excluded at the user’s request. No held-out optimized '
             'reference is supplied to generation or retrieval.', '',
             'Execution order: Calcite → LearnedRewrite → LLM-R² → R-Bot. This is an expected '
             'cost order, not a measured ranking. LLM-guided systems use the user-approved '
             'Bedrock `mistral.ministral-3-14b-instruct` in `us-east-2` and must be labeled '
             'adaptations, not exact paper reproductions.', '',
             '## Evaluation protocol', '',
             'DuckDB 1.4.3; two threads; 12 GB memory limit; standard DuckDB optimization enabled. '
             'Exact fixture-result verification includes output column names/types, duplicate '
             'multiplicity and ordered output where required. Empty results are unverifiable. '
             'A match on one fixture is empirical evidence, not a proof for all databases.', '',
             'Timing uses a warm-up and five alternating original/rewrite executions; medians '
             'form the speedup. A rewrite qualifies only when speedup is **strictly greater '
             'than 1.1× in both independent timing rounds**. Each equivalence/timing phase has '
             'a 300-second limit; fixture setup has a 120-second limit. Generation has a '
             '60-second JVM-response cap. Generation and measurement run separately.', '',
             'All queries remain in the denominator. Unsupported SQL, failures, unverified '
             'rewrites and unchanged copies use the original at 1× in the fallback geomean. '
             'Verified slowdowns remain slowdowns; this metric does not select winners using '
             'test latency. Strict output-schema failures are retained without manual repairs.', '',
             'Schema conversion retains column types and omits keys/constraints consistently. '
             'Existing database cardinalities come from DuckDB catalog estimates; ID fixtures '
             'use a zero-row schema and an explicit unknown-cardinality default of 1,000 for '
             'cost-based search. Data is materialized normally for verification and timing.', '',
             '## Results', '',
             '| Baseline | Set | Evaluated | Verified changed + timed | >1.1× twice | '
             'Geomean (verified changed) | Geomean (all, original fallback) |',
             '|---|---|---:|---:|---:|---:|---:|']
    details = []
    for name in ('calcite', 'learned', 'llmr2', 'rbot'):
        path = DIRECTORY / name / 'evaluation.jsonl'
        records = read_jsonl(path) if path.exists() else []
        keys = {(r['eval_set'], r['query_index']) for r in records}
        if len(keys) != len(records):
            raise ValueError(f'Duplicate results in {path}')
        if any(r['eval_set'] != 'ood_test' for r in records):
            raise ValueError('ID test queries must not be evaluated')
        complete = len(records) == 271
        if not complete:
            stopped = (DIRECTORY / name / 'stop.json').exists()
            state = 'Cancelled by user' if stopped else 'Pending/in progress'
            lines.append(f'| {name} | {state} | {len(records)}/271 | — | — | — | — |')
            continue
        summary = summarize(records)
        for split, stats in summary.items():
            speeds = [r['paired_speedup'] for r in records if r['eval_set'] == split
                      and r['status'] in {'qualified', 'below_threshold', 'not_confirmed', 'confirmation_error'}
                      and r.get('paired_speedup')]
            stats['median_paired_speedup_equivalent_changed'] = statistics.median(speeds) if speeds else None
        (path.parent / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        for split, stats in summary.items():
            fmt = lambda x: f'{x:.4f}×' if x is not None else '—'
            lines.append(f'| {name} | {split} | {stats["queries"]} | {stats["equivalent_changed"]} | '
                         f'{stats["qualified_over_1.1x_both_rounds"]} | '
                         f'{fmt(stats["geomean_paired_speedup_equivalent_changed"])} | '
                         f'{fmt(stats["geomean_speedup_with_original_fallback"])} |')
            details += [f'### {name}: {split}', '', 'Status counts: ' +
                        ', '.join(f'`{k}`: {v}' for k, v in sorted(stats['status_counts'].items())) + '.', '']
    lines += ['', *details, '## Implementation and provenance', '',
              '- **Calcite heuristic:** upstream R-Bot Calcite engine, alphabetically ordered 37 '
              '`NORMAL_RULES`, one rewrite round, plus its released semijoin cleanup and prune-empty '
              'steps. This is a specified heuristic baseline, not a claim to enable every Calcite rule.',
              '- **LearnedRewrite:** released standalone Java MCTS demo, budget 20, exploration 0.1, '
              'one search worker, seven operator rule groups, released Calcite internal cost. '
              'This does not reproduce the paper’s learned PostgreSQL cost estimator. Upstream '
              'Java tie-breaking is unseeded.',
              '- **LLM-R² (SentBERT, Bedrock adaptation):** released `method=sentbert` retrieval, '
              'MiniLM-L6-v2 CPU embeddings, one nearest public demonstration from the corresponding '
              'dataset pool (TPC-DS uses DSB), released rule-selection prompt and sequential Hep '
              'rule application. Bedrock Ministral replaces GPT-3.5-Turbo. Public demonstration '
              'originals matching held-out literal-normalized SQL ASTs are excluded. Rewritten '
              'reference SQL is not provided to the model. This does not claim full template '
              'disjointness or unknown pretraining disjointness. The public contrastive weights '
              'are incompatible with the public encoder (missing `mlp_c`/`fc1`/`fc2`, unexpected '
              '`ffn` layers), so that selector is not used; this is the released SentBERT variant '
              'rather than the paper’s full contrastive system.',
              '- **R-Bot:** pending; results are not inferred from other baselines.', '',
              'Pinned source commits, runtime JAR checksums and removed stale signature metadata '
              'are recorded in [sources.json](benchmarks/rule_baselines/v8/sources.json). '
              'No Java bytecode is modified. Each baseline directory contains generation and '
              'evaluation JSONL journals, exact input hashes, and run settings.', '',
              'Sources: [Calcite](https://calcite.apache.org/), '
              '[LearnedRewrite](https://github.com/XuanheZhou/LearnedRewrite), '
              '[LLM-R²](https://github.com/DAMO-NLP-SG/LLM-R2), '
              '[R-Bot](https://github.com/curtis-sun/LLM4Rewrite).', '',
              '## Reproduce', '', '```sh',
              'python scripts/prepare_rule_baselines.py --root /private/tmp/sql-rule-baselines',
              'python scripts/run_rule_baselines.py --baseline calcite --phase generate \\',
              '  --jar /private/tmp/sql-rule-baselines/rbot-calcite-runtime.jar',
              'python scripts/run_rule_baselines.py --baseline calcite --phase evaluate \\',
              '  --jar /private/tmp/sql-rule-baselines/rbot-calcite-runtime.jar',
              'python scripts/report_rule_baselines.py', '```', '',
              'Use an isolated environment with `duckdb==1.4.3` and `JPype1` and Java >=11. '
              'Replace `calcite` with `learned` and use `learned-runtime.jar` for the MCTS baseline. '
              'Journals resume by query ID and validate input hashes.', '']
    (ROOT / 'RULE_BASED_RESULTS.md').write_text('\n'.join(lines))


if __name__ == '__main__':
    main()
