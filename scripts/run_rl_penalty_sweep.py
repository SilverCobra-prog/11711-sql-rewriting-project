"""GRPO same-plan penalty sweep: train three iterative-GRPO adapters on Colab, then evaluate.

Each variant (ministral_sft_common.EXPERIMENTS rl100_pen05 / rl100_pen1 / rl100_pen2) is the
multi-turn tool GRPO of scripts/train_iterative_grpo.py, with the tool-call replay fixed, from
the base model with a fresh LoRA on the same 100 v8 golden training queries
(benchmarks/rl/v8_golden100_seed11711.jsonl). Only the reward for a submission whose SQL AST
or DuckDB physical plan equals the original's differs: -0.5, -1 or -2. Everything else in the
reward is unchanged (invalid, inequivalent or timeout = -2; otherwise 0.10 + 0.75 speed +
0.15 resources).

Phases:
  1. Colab: one session per variant (run_colab_ministral_sft.py --tag rl100-penXX), up to
     --concurrency at a time. Each prepares the training databases and fixtures, trains
     (25 updates of 4 prompts x 4 rollouts), merges the adapter and generates one greedy
     single-turn rewrite per query, with the SFT prompt, for validation (100), OOD test (271)
     and ID test (35). The controller downloads each zip and always stops its session.
  2. Local: scripts/evaluate_ministral_sft.py scores every variant, one at a time so timings
     do not compete (exact result equivalence on the benchmark fixture; paired timing,
     5 alternating runs; a confirmation round above 1.1x).
  3. Writes benchmarks/results/rl100-penalty-sweep[-smoke].json and prints a table per eval
     set: equivalence rate, equivalent rewrites, faster/slower, >1.1x, median and geometric
     mean speedup over equivalent rewrites, and total time reduction 100 * (O - R) / R.

The default GPU is a 40 GB A100: QLoRA training (NF4 base, BF16 LoRA) next to a colocated vLLM
serving the same weights as online FP8, reloaded after every update (train_iterative_grpo.py
--quantization nf4). About 10 minutes per update, so about 4 hours of training per variant.
--gpu G4 or H100 trains in BF16 as the original 8-GPU run did per process. Colab gives this
account one A100 session at a time; use --concurrency 1 there. Run a smoke test first (2 updates
on 8 queries, 4 queries per eval set):

    python scripts/run_rl_penalty_sweep.py --smoke
    python scripts/run_rl_penalty_sweep.py                    # all three, in parallel
    python scripts/run_rl_penalty_sweep.py --concurrency 1    # one session at a time
    python scripts/run_rl_penalty_sweep.py --skip-colab       # evaluate downloaded results only

Rerunning skips downloaded experiments (the controller) and evaluated rewrites (the evaluator).
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import ministral_sft_common as common  # noqa: E402
from run_colab_ministral_sft import GPU_NAMES  # noqa: E402

VARIANTS = ['rl100_pen05', 'rl100_pen1', 'rl100_pen2']
EVAL_SETS = {'eval_golden_val100': 'Validation (100)', 'eval_test271': 'OOD test (271)', 'eval_id_test35': 'ID test (35)'}


def folder(name, args):
    """The results folder run_colab_ministral_sft.py uses for --tag rl100-penXX."""
    suffix = ('-smoke' if args.smoke else '') + ('' if args.gpu == 'A100' else '-' + args.gpu.lower())
    return ROOT / 'benchmarks/results' / ('ministral-' + name.replace('_', '-') + suffix)


def train_on_colab(args):
    pending = [n for n in args.experiments if not (folder(n, args) / n / 'responses.jsonl').exists()]
    running = {}
    failed = []
    while pending or running:
        while pending and len(running) < args.concurrency:
            name = pending.pop(0)
            work = folder(name, args); work.mkdir(parents=True, exist_ok=True)
            command = ['uvx', '--from', 'google-colab-cli', 'python', str(ROOT / 'scripts/run_colab_ministral_sft.py'),
                       '--gpu', args.gpu, '--tag', name.replace('_', '-'), '--experiments', name,
                       '--max-hours', str(args.max_hours), '--aws-profile', args.aws_profile,
                       '--allocation-retries', str(args.allocation_retries),
                       *(['--smoke'] if args.smoke else [])]
            log = (work / 'controller.log').open('a')
            print(f'{name}: launching on a Colab {args.gpu}; log {work / "controller.log"}', flush=True)
            running[name] = (subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT), log)
            time.sleep(60)   # stagger launches: database URLs, bundle upload
        for name, (process, log) in list(running.items()):
            if process.poll() is not None:
                log.close(); del running[name]
                ok = process.returncode == 0 and (folder(name, args) / name / 'responses.jsonl').exists()
                print(f'{name}: Colab run {"finished" if ok else "FAILED (see controller.log, runtime.log)"}', flush=True)
                if not ok:
                    failed.append(name)
        time.sleep(30)
    return failed


def evaluate(args):
    for name in args.experiments:
        work = folder(name, args)
        if not (work / name / 'responses.jsonl').exists():
            print(f'{name}: no responses yet; not evaluated', flush=True)
            continue
        print(f'{name}: evaluating locally', flush=True)
        with (work / f'eval_{name}.log').open('a') as log:
            subprocess.run(['uv', 'run', str(ROOT / 'scripts/evaluate_ministral_sft.py'), '--results', str(work),
                            '--experiments', name, '--split', str(ROOT / 'benchmarks/splits/v8')],
                           cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)


def report(args):
    table = {}
    for name in args.experiments:
        path = folder(name, args) / 'evaluation_summary.json'
        if path.exists() and name in (summary := json.loads(path.read_text(encoding='utf-8'))):
            table[name] = summary[name]
    out = ROOT / 'benchmarks/results' / ('rl100-penalty-sweep' + ('-smoke' if args.smoke else '') + '.json')
    out.write_text(json.dumps({'query_set': common.RL_QUERY_SET, 'gpu': args.gpu,
                               'penalties': {n: common.EXPERIMENTS[n]['iterative_penalty'] for n in args.experiments},
                               'results': table}, indent=2) + '\n', encoding='utf-8')
    fmt = lambda v, f: '-' if v is None else format(v, f)
    rows = [('Equivalence rate', lambda s: fmt(100 * s['equivalence_rate'], '.1f') + '%'),
            ('Equivalent rewrites', lambda s: str(s['equivalent_changed'])),
            ('Faster (equivalent)', lambda s: str(s['faster_equivalent'])),
            ('Slower (equivalent)', lambda s: str(s['slower_equivalent'])),
            ('>1.1x, first round', lambda s: str(s['faster_over_1.1x_first_round'])),
            ('>1.1x, both rounds', lambda s: str(s['qualified_over_1.1x_both_rounds'])),
            ('Median speedup (equivalent)', lambda s: fmt(s['median_paired_speedup_equivalent_changed_exact'], '.3f') + 'x'),
            ('Geomean speedup (equivalent)', lambda s: fmt(s['geomean_paired_speedup_equivalent_changed'], '.3f') + 'x'),
            ('Total time reduction 100(O-R)/R', lambda s: fmt(s['total_time_reduction_pct_over_rewrite'], '.2f') + '%')]
    for eval_set, title in EVAL_SETS.items():
        present = [n for n in table if eval_set in table[n]]
        if not present:
            continue
        print(f'\n{title}\n| Metric | ' + ' | '.join(f'penalty -{common.EXPERIMENTS[n]["iterative_penalty"]:g}' for n in present) + ' |')
        print('| --- |' + ' ---: |' * len(present))
        for label, cell in rows:
            print(f'| {label} | ' + ' | '.join(cell(table[n][eval_set]) for n in present) + ' |')
    print(f'\nWrote {out}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--experiments', default=','.join(VARIANTS))
    parser.add_argument('--gpu', choices=('A100', 'G4', 'H100'), default='A100',
                        help='A100 (40 GB): QLoRA, NF4 base and 4-bit vLLM rollouts; G4/H100: BF16 as checkpoint 185')
    parser.add_argument('--concurrency', type=int, default=3, help='Colab sessions at once (one variant each)')
    parser.add_argument('--max-hours', type=float, default=23.5, help='per Colab session; training stops at 20 h')
    parser.add_argument('--smoke', action='store_true', help='2 updates on 8 queries; 4 queries per eval set')
    parser.add_argument('--aws-profile', default='sqlrw3', help='AWS profile that can read the benchmark databases')
    parser.add_argument('--allocation-retries', type=int, default=40,
                        help='retries while Colab has no GPU (HTTP 503), 2-10 min apart; 40 is about 6.5 h')
    parser.add_argument('--skip-colab', action='store_true', help='only evaluate and report downloaded results')
    parser.add_argument('--skip-eval', action='store_true', help='only run the Colab phase')
    args = parser.parse_args()
    args.experiments = [e.strip() for e in args.experiments.split(',') if e.strip()]
    if unknown := [e for e in args.experiments if common.EXPERIMENTS.get(e, {}).get('iterative_penalty') is None]:
        parser.error(f'not iterative-GRPO experiments: {unknown}')
    assert args.gpu in GPU_NAMES
    failed = [] if args.skip_colab else train_on_colab(args)
    if not args.skip_eval:
        evaluate(args)
        report(args)
    if failed:
        raise SystemExit(f'Colab runs failed: {failed}')


if __name__ == '__main__':
    main()
