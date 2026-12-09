"""Compare terminal training outcomes across the controlled reward pilots."""
from collections import Counter
import json
from pathlib import Path
import statistics


def report(directory):
    directory = Path(directory)
    rows = []
    for arm in ('same-plan-0p5', 'same-plan-1p0', 'same-plan-2p0'):
        root = directory / arm
        receipt_path = root / 'grpo_training.json'
        if not receipt_path.exists():
            continue
        receipt = json.loads(receipt_path.read_text())
        episodes = [json.loads(line) for path in sorted(root.glob('final_rewards_rank*.jsonl'))
                    for line in path.read_text().splitlines() if line.strip()]
        outcomes = Counter(e['outcome'] for e in episodes)
        no_effect = outcomes['same_plan'] + outcomes['trivial_ast']
        changed = sum(count for outcome, count in outcomes.items() if outcome.startswith('speedup='))
        failure = len(episodes) - no_effect - changed
        denominator = len(episodes) or 1
        rows.append(dict(arm=arm, same_plan_reward=-receipt['reward_settings']['same_plan_penalty'],
            steps=receipt['optimizer_steps'], training_queries=receipt['golden_queries'],
            logged_trajectories=len(episodes), distinct_task_ids=len({str(e['task_id']) for e in episodes}),
            no_effect_trajectories=no_effect, no_effect_fraction=no_effect / denominator,
            changed_equivalent_trajectories=changed, changed_equivalent_fraction=changed / denominator,
            failed_trajectories=failure, failure_fraction=failure / denominator,
            mean_terminal_reward=statistics.mean(e['reward'] for e in episodes) if episodes else None,
            outcome_counts=dict(outcomes), train_seconds=receipt['train_seconds']))
        rows[-1].update(gpu=receipt.get('gpu'), world_size=receipt.get('world_size'),
                        rollout_backend=receipt.get('rollouts'),
                        starting_policy=receipt.get('starting_policy'))
    result = dict(complete=len(rows) == 3, scope='training diagnostics on the same 100 v8 golden queries; one seed',
                  arms=rows, heldout_evaluation='not performed; do not claim validation or test improvements',
                  caution='Reward magnitudes differ across arms, so raw mean reward is not a common selection metric.')
    (directory / 'pilot_metrics.json').write_text(json.dumps(result, indent=2) + '\n')
    lines = ['# Same-plan reward penalty pilot', '',
             'Three independent fresh-LoRA GRPO runs on the same 100 training queries, '
             '25 updates each. The sole reward change is the same-AST-or-physical-plan '
             'penalty. Invalid outputs and timeouts remain -2.', '',
             '| Penalty | Updates | Training queries | Logged trajectories | Same AST/plan | Changed, equivalent plan | Failed |',
             '|---|---:|---:|---:|---:|---:|---:|']
    for r in rows:
        lines.append(f'| {r["same_plan_reward"]:g} | {r["steps"]} | {r["training_queries"]} | '
                     f'{r["logged_trajectories"]} | {r["no_effect_fraction"]:.1%} | '
                     f'{r["changed_equivalent_fraction"]:.1%} | {r["failure_fraction"]:.1%} |')
    lines += ['', 'These are training outcomes, not held-out results. Raw mean rewards '
              'use different reward scales and cannot establish which penalty generalizes best. '
              'The full per-trajectory journals and per-step logs are saved alongside the adapters.', '']
    lines += ['## Execution hardware', '',
              '| Penalty | GPU | GPU count | Rollout backend |', '|---|---|---:|---|']
    for r in rows:
        lines.append(f'| {r["same_plan_reward"]:g} | {r["gpu"]} | {r["world_size"]} | {r["rollout_backend"]} |')
    lines += ['', 'Hardware and rollout backends may differ because of capacity limits. '
              'These can affect sampling and measured SQL timings, so this is an exploratory '
              'pilot rather than a strictly controlled hardware-matched ablation.', '']
    (directory / 'REWARD_PENALTY_PILOT.md').write_text('\n'.join(lines))
    return result


if __name__ == '__main__':
    import sys
    print(json.dumps(report(sys.argv[1]), indent=2))
