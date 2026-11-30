# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3", "boto3>=1.40", "botocore[crt]>=1.40"]
# ///
"""Benchmark saved zero-shot candidates after cloud generation and endpoint cleanup."""
import argparse
import csv
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import time

import boto3

from benchmark_duckdb import BASE, ROOT, UNLIMITED_MEMORY, checksum
from benchmark_blind_rewrites import run_attempt
from blind_rewrite_pass import read_jsonl
from execute_all_queries import FIELDS
from query_diagnostics import save
from stream_blind_rewrites import StreamingBenchmark
from summarize_rewrite_timings import timing_row, summarize


def write_csv(path, records):
    fields = list(dict.fromkeys(k for row in records for k in row))
    temporary = path.with_suffix('.csv.part')
    with temporary.open('w', newline='') as target:
        writer = csv.DictWriter(target, fieldnames=fields); writer.writeheader(); writer.writerows(records)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-dir', type=Path, default=BASE / 'results/qwen35-9b-zero-shot-test-v1')
    parser.add_argument('--wait', action='store_true')
    parser.add_argument('--no-push', action='store_true')
    parser.add_argument('--colab', action='store_true', help='Evaluate imported Colab NF4 outputs, without AWS access')
    parser.add_argument('--few-shot', action='store_true', help='Evaluate the separate frozen three-shot Colab run')
    parser.add_argument('--grpo', action='store_true', help='Evaluate the GRPO-trained (3 rewrites per prompt) Colab run')
    args = parser.parse_args(); run = args.work_dir.resolve()
    if args.few_shot and args.grpo: parser.error('Choose one experiment')
    if args.few_shot or args.grpo: args.colab = True
    import grpo_common
    experiment = (grpo_common.EXPERIMENT if args.grpo else
                  'qwen35-9b-colab-nf4-three-shot-test-v1' if args.few_shot else 'qwen35-9b-colab-nf4-test-v1')
    prefix = (grpo_common.ARTIFACT_PREFIX if args.grpo else 'qwen35_9b_colab_three_shot' if args.few_shot else
              'qwen35_9b_colab_nf4' if args.colab else 'qwen35_9b')
    public = BASE / (prefix + '_benchmark.status.json')
    def progress(phase, **extra):
        save(public, {'status': phase, 'model_id': 'Qwen/Qwen3.5-9B',
                      'updated_utc': datetime.now(timezone.utc).isoformat(), **extra})
    def cloud_finished():
        if args.colab:
            if not (run / 'generation_complete.json').exists(): return False
            receipt = json.loads((run / 'generation_complete.json').read_text())
            return receipt.get('experiment') == experiment and receipt.get('phase') == 'complete'
        if not all((run / name).exists() for name in ('generation_complete.json', 'cleanup.json', 'deployment.json')):
            return False
        cleanup = json.loads((run / 'cleanup.json').read_text())
        deployment = json.loads((run / 'deployment.json').read_text())
        return cleanup.get('endpoint_deleted') and cleanup.get('endpoint') == deployment.get('endpoint')
    if args.wait:
        while not cloud_finished():
            progress('waiting_for_generation_and_endpoint_cleanup')
            cloud = BASE / ('unused_colab_cloud_status.json' if args.colab else 'qwen35_9b_zero_shot.status.json')
            if cloud.exists() and json.loads(cloud.read_text()).get('status') == 'needs_attention':
                progress('blocked_by_cloud_generation_error'); return 1
            print('Waiting for generation and endpoint cleanup', flush=True); time.sleep(30)
    if not cloud_finished():
        raise ValueError('Generation and endpoint cleanup must finish before timing')
    if not args.colab and not json.loads((run / 'cleanup.json').read_text()).get('endpoint_deleted'):
        raise ValueError('Cloud endpoint cleanup not confirmed')
    lock = (run / 'benchmark.lock').open('a'); fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        prepared = json.loads((run / 'prepare.json').read_text())
        for name in ('inputs.jsonl', 'requests.jsonl'):
            if checksum(run / name) != prepared[name + '_sha256']: raise ValueError('Prepared input changed')
        if prepared['test_manifest_sha256'] != checksum(BASE / 'splits/v1/test.jsonl'):
            raise ValueError('Frozen test population differs')
        inputs = read_jsonl(run / 'inputs.jsonl'); requests = read_jsonl(run / 'requests.jsonl')
        if len(inputs) != 1121: raise ValueError('Wrong held-out population')
        csv.field_size_limit(2**31 - 1)
        with (BASE / 'execution_profiled_fair.csv').open(newline='') as source:
            originals = {int(r['query_index']): r for r in csv.DictReader(source)}
        records = []; directory = run / 'baseline'; shared = directory / 'databases'; shared.mkdir(parents=True, exist_ok=True)
        baseline_path = BASE / (prefix + '_baseline.csv')
        progress('preparing_baselines', queries=len(inputs))
        for row in inputs:
            index = row['query_index']; task = row['task']; original = originals.get(index)
            checkpoint = directory / 'outcomes' / f'{index:06d}.json'
            if original and original['source_sha256'] == task['source_sha256']:
                record = {**original, 'baseline_origin': 'carried_original_profiled_run'}
            elif checkpoint.exists(): record = json.loads(checkpoint.read_text())
            else:
                result, _ = run_attempt(directory, shared, task, 'baseline', 300)
                record = {**{k: task.get(k, '') for k in FIELDS}, **result, 'query_index': index,
                          'memory_limit': UNLIMITED_MEMORY, 'timeout_seconds': 300,
                          'baseline_origin': 'new_supplemental_case'}
                save(checkpoint, record)
            records.append(record)
        write_csv(baseline_path, records)
        output = BASE / (prefix + ('_rewrites.csv' if args.few_shot or args.grpo else '_zero_shot.csv'))
        runner = StreamingBenchmark(run, run / 'benchmark', baseline_path, output, inputs, 300, 3600, 8)
        progress('benchmarking', queries=len(inputs))
        for request in requests:
            path = run / 'responses' / (request['request_key'] + '.json')
            if not path.exists(): raise ValueError('Model output missing')
            runner.accept(request, json.loads(path.read_text()))
        runner.retries(); runner.publish('complete')
        with output.open(newline='') as source: rows = list(csv.DictReader(source))
        splits = {r['query_index']: r['split'] for r in inputs}
        generations = {r['query_index']: json.loads((run / 'responses' / (r['request_key'] + '.json')).read_text())
                       for r in inputs} if args.colab else {}
        for row in rows:
            row.update(split=splits[int(row['query_index'])], shot_count=prepared['shot_count'], rewrite_attempt=1,
                       model_revision=prepared['model_revision'])
            if args.colab:
                session = generations[int(row['query_index'])].get('session', {})
                row.update(experiment=experiment, quantization='nf4', compute_dtype='float16',
                    generation_engine=session.get('engine', 'transformers'),
                    generation_runtime_variant=session.get('runtime_variant', 'transformers-nf4-single-request'),
                    generation_gpu=session.get('gpu', ''), generation_concurrency=session.get('max_concurrency', 1),
                    generation_software=json.dumps(session.get('software', {}), sort_keys=True),
                    generation_runner_sha256=session.get('runner_sha256', ''))
                if args.few_shot: row['examples_sha256'] = prepared['examples_sha256']
                if args.grpo:
                    row.update(adapter_sha256=prepared['adapter_sha256'],
                               grpo_num_generations=prepared['grpo_num_generations'],
                               grpo_optimizer_steps=prepared['grpo_optimizer_steps'])
        write_csv(output, rows)
        progress('checking_equivalence', queries=len(inputs))
        subprocess.run(['uv', 'run', 'scripts/verify_rewrite_results.py', '--input', str(output),
            '--output', str(BASE / (prefix + '_equivalence.csv')), '--work-dir', str(run / 'equivalence'),
            '--wait-for', str(run / 'generation_complete.json'), '--tasks-from', str(run / 'inputs.jsonl'),
            '--baseline', str(baseline_path), '--upgrade-runner'], cwd=ROOT, check=True)
        subprocess.run([sys.executable, 'scripts/summarize_rewrite_timings.py', '--input', str(output),
            '--output', str(BASE / (prefix + '_timing_comparison.csv'))], cwd=ROOT, check=True)
        summary_path = BASE / (prefix + '_timing_comparison.summary.json')
        summary = json.loads(summary_path.read_text())
        with output.open(newline='') as source: qualified_rows = [timing_row(r) for r in csv.DictReader(source)]
        summary['by_split'] = {split: summarize([r for r in qualified_rows if r['split'] == split])
                               for split in ('id_test', 'ood_test')}
        save(summary_path, summary)
        if args.few_shot or args.grpo:
            subprocess.run([sys.executable, 'scripts/compare_colab_shots.py', *(['--grpo'] if args.grpo else [])],
                           cwd=ROOT, check=True)
        progress('complete', queries=len(inputs))
        if args.colab:
            # No AWS credentials, upload fees or repository credentials needed on Colab.
            # Import/evaluation is local; publish these separate artifacts explicitly.
            return 0
        artifacts = [p for p in BASE.glob('qwen35_9b*') if p.is_file()]
        session = boto3.Session(region_name='us-east-2'); s3 = session.client('s3')
        for path in artifacts:
            s3.upload_file(str(path), 'sql-rewriting-data-617847241307-use2-20261122',
                'datasets/v1/experiments/qwen35-9b-zero-shot-test-v1/' + path.name,
                ExtraArgs={'ServerSideEncryption': 'AES256'})
        if not args.no_push:
            extra = [ROOT / 'scripts/sagemaker_zero_shot.py', ROOT / 'scripts/test_sagemaker_zero_shot.py',
                     ROOT / 'scripts/benchmark_stored_heldout.py', BASE / 'QWEN35_SAGEMAKER_ZERO_SHOT.md',
                     ROOT / 'scripts/verify_rewrite_results.py', ROOT / 'scripts/summarize_rewrite_timings.py']
            paths = [str(p.relative_to(ROOT)) for p in artifacts + extra]
            def git(*options): return subprocess.check_output(['git', *options], cwd=ROOT, text=True).strip()
            if git('branch', '--show-current') != 'main' or git('remote', 'get-url', 'origin') != 'https://github.com/SilverCobra-prog/11711-sql-rewriting-project':
                raise ValueError('Repository identity changed')
            if set(git('diff', '--cached', '--name-only').splitlines()) - set(paths):
                raise ValueError('Unrelated staged changes; final push needs review')
            subprocess.run(['git', 'add', '--', *paths], cwd=ROOT, check=True)
            subprocess.run(['git', 'diff', '--cached', '--check'], cwd=ROOT, check=True)
            if git('diff', '--cached', '--name-only'):
                subprocess.run(['git', 'commit', '-m', 'Record Qwen3.5-9B held-out SageMaker zero-shot benchmark'], cwd=ROOT, check=True)
            subprocess.run(['git', 'push', 'origin', 'main'], cwd=ROOT, check=True)
        return 0
    except Exception as error:
        progress('needs_attention', error=str(error)); raise


if __name__ == '__main__':
    raise SystemExit(main())
