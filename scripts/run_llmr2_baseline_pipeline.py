"""Run OOD-only LLM-R2 generation, measurement, report, then commit the results.

No GPU/Modal workload. Every phase is resumable. Aborts on incomplete coverage or
source changes, and stages only this experiment's known files for its commit.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from manual_pass_harness import read_jsonl, utc_now
from run_rule_baselines import ROOT, OUT


def main():
    directory = OUT / 'llmr2'
    directory.mkdir(parents=True, exist_ok=True)
    scripts = ['scripts/run_llmr2_baseline_pipeline.py', 'scripts/run_llmr2_bedrock.py',
               'scripts/run_rule_baselines.py', 'scripts/rule_baseline_worker.py', 'scripts/report_rule_baselines.py']
    hashes = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in scripts}
    commands = [
        ('generation', [sys.executable, 'scripts/run_llmr2_bedrock.py', '--selector', 'sentbert']),
        ('evaluation', [sys.executable, 'scripts/run_rule_baselines.py', '--baseline', 'llmr2',
                        '--jar', '/private/tmp/sql-rule-baselines/llmr2-runtime.jar', '--phase', 'evaluate']),
        ('report', [sys.executable, 'scripts/report_rule_baselines.py']),
    ]
    status_path = directory / 'pipeline.json'
    state = dict(pid=os.getpid(), started_utc=utc_now(), scope='271 OOD queries only', code_sha256=hashes)
    def update(**details):
        state.update(details, updated_utc=utc_now())
        status_path.write_text(json.dumps(state, indent=2) + '\n')
    try:
        for phase, command in commands:
            print(f'LLM-R2 pipeline: {phase}', flush=True)
            with subprocess.Popen(command, cwd=ROOT) as process:
                update(phase=phase, child_pid=process.pid, status='running')
                result = process.wait()
                if result:
                    raise subprocess.CalledProcessError(result, command)
            if phase in ('generation', 'evaluation'):
                rows = read_jsonl(directory / (phase + '.jsonl'))
                expected = {r['query_index']: r['input_sha256'] for r in read_jsonl(ROOT / 'benchmarks/splits/v8/ood_test.jsonl')}
                actual = {r['query_index']: r['input_sha256'] for r in rows}
                if len(rows) != 271 or actual != expected or any(r['eval_set'] != 'ood_test' for r in rows):
                    raise ValueError(f'{phase}: incomplete/incorrect OOD coverage')
        for name, original in hashes.items():
            if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != original:
                raise ValueError(f'{name} changed during the experiment; review before committing')
        update(phase='commit', status='running', child_pid=None)
        files = [*scripts, 'benchmarks/rule_baselines/v8/README.md', 'benchmarks/rule_baselines/v8/.gitignore',
                 *[str(path.relative_to(ROOT)) for path in directory.glob('*.json*')
                   if path.name not in ('pipeline.json', 'status.json')],
                 *[str(path.relative_to(ROOT)) for path in (OUT / 'learned').glob('*.json*')]]
        subprocess.run(['git', 'add', '--', *files], cwd=ROOT, check=True)
        # --only prevents unrelated pre-staged changes from entering this commit.
        subprocess.run(['git', 'commit', '--only', '-m', 'Evaluate LLM-R2 SentBERT Bedrock adaptation on 271 OOD queries',
                        '--', *files], cwd=ROOT, check=True)
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        update(status='complete', phase='complete', commit=commit, child_pid=None)
        print(f'Completed and committed LLM-R2 baseline: {commit}', flush=True)
    except BaseException as error:
        update(status='stopped_with_error', error=str(error))
        raise


if __name__ == '__main__':
    main()
