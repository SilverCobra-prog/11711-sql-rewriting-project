"""Checkpoint an existing test-only Colab job through the official CLI; release GPU on exit.

Run with: uvx --from google-colab-cli python scripts/monitor_colab_a100.py
No new runtime or compute-unit purchase is made by this script.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import zipfile

from colab_cli.auth import AuthProvider, get_credentials
from colab_cli.common import state
from colab_cli.contents import ContentsClient
from colab_cli.runtime import ColabRuntime

try:
    import fcntl
    def lock_exclusive(handle): fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
except ImportError:  # Windows controller
    import msvcrt
    def lock_exclusive(handle): msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / 'benchmarks/results/colab-cli-a100'
EXPERIMENT = 'qwen35-9b-colab-nf4-test-v1'
PUBLIC = ROOT / 'benchmarks/qwen35_9b_colab_a100.status.json'
CLI = ['uvx', '--from', 'google-colab-cli', 'colab', '--auth', 'oauth2']
ARTIFACT_PREFIX = 'qwen35_9b_colab_nf4'
SNAPSHOT = r'''
from pathlib import Path
import json,os,subprocess,zipfile
run=Path('/content/qwen35-9b-colab-nf4-test-v1')
complete_at_start=(run/'generation_complete.json').exists()
active=subprocess.run(['pgrep','-f',r'^(/usr/bin/python3|/content/qwen-vllm-env/bin/python) -u /content/11711-sql-rewriting-project/scripts/(colab_zero_shot.py generate|colab_vllm_zero_shot.py (--(few-shot|grpo) )?--work-dir)'],capture_output=True).returncode==0
partial=Path('/content/qwen35-checkpoints.zip.part')
with zipfile.ZipFile(partial,'w',compression=zipfile.ZIP_DEFLATED) as archive:
 for path in sorted(run.rglob('*')):
  if not path.is_file() or path.name.endswith(('.part','.lock')): continue
  if path.name=='generation_complete.json' and not complete_at_start: continue
  archive.write(path,path.relative_to(run))
 log=Path('/content/qwen-vllm-run.log')
 if log.exists(): archive.write(log,'vllm-run.log')
 receipt=Path('/content/qwen-vllm-setup-complete.json')
 if receipt.exists(): archive.write(receipt,'kernel-build.json')
 archive.writestr('_cloud_process.json',json.dumps({'worker_active':active}))
os.replace(partial,'/content/qwen35-checkpoints.zip')
'''


def save(path, value):
    part = path.with_suffix(path.suffix + '.part')
    part.write_text(json.dumps(value, indent=2) + '\n'); part.replace(path)


def backup(session):
    # A temporary CPU-only kernel on the SAME VM creates one bulk snapshot.
    # No runtime is allocated and the busy model kernel is left untouched.
    saved_session = state.get_session(session)
    client = ContentsClient(saved_session)
    control = ColabRuntime(saved_session.url, saved_session.token)
    owned = False
    try:
        if control.kernel_client.id == saved_session.kernel_id:
            raise RuntimeError('Snapshot kernel is not separate from the model kernel')
        owned = True
        outputs = control.execute_code(SNAPSHOT, timeout=120)
        if any(o.get('output_type') == 'error' for o in outputs): raise RuntimeError('Remote snapshot failed')
    finally:
        control.stop(shutdown_kernel=owned)
    part = WORK / 'latest-checkpoints.zip.part'
    client.download('/content/qwen35-checkpoints.zip', str(part))
    with zipfile.ZipFile(part) as archive:
        if archive.testzip() is not None: raise ValueError('Corrupt checkpoint transfer')
        prepared = json.loads(archive.read('prepare.json'))
        if prepared['queries'] != 1121: raise ValueError('Checkpoint is not the frozen test population')
        rows = [json.loads(archive.read(n)) for n in archive.namelist()
                if n.startswith('responses/') and n.endswith('.json')]
        expected = {json.loads(line)['request_key'] for line in archive.read('requests.jsonl').decode().splitlines()}
        observed = {r['request_key'] for r in rows}
        if len(expected) != 1114 or not observed <= expected: raise ValueError('Unexpected response key or cohort')
        for row in rows:
            if row['status'] == 'generated' and hashlib.sha256(row['candidate_sql'].encode()).hexdigest() != row['candidate_sha256']:
                raise ValueError('Candidate checksum differs')
        complete = 'generation_complete.json' in archive.namelist() and observed == expected
        worker = json.loads(archive.read('_cloud_process.json'))['worker_active']
        throughput = json.loads(archive.read('vllm-throughput.json')) if 'vllm-throughput.json' in archive.namelist() else None
    path = WORK / 'latest-checkpoints.zip'; part.replace(path)
    return path, rows, complete, worker, throughput


def upload_drive(http, path):
    receipt_path = WORK / 'drive-backup.json'
    if receipt_path.exists(): receipt = json.loads(receipt_path.read_text())
    else:
        response = http.post('https://www.googleapis.com/drive/v3/files',
            params={'fields': 'id,webViewLink'}, json={'name': EXPERIMENT + '-checkpoints.zip',
            'mimeType': 'application/zip', 'description': 'Resumable test-only Qwen SQL rewrite outputs; no model weights or credentials.'},
            timeout=60)
        response.raise_for_status(); receipt = response.json(); save(receipt_path, receipt)
    with path.open('rb') as source:
        response = http.patch('https://www.googleapis.com/upload/drive/v3/files/' + receipt['id'],
            params={'uploadType': 'media'}, data=source,
            headers={'Content-Type': 'application/zip'}, timeout=120)
    response.raise_for_status()
    return receipt.get('webViewLink', 'https://drive.google.com/file/d/' + receipt['id'] + '/view')


def publish_results():
    def git(*arguments):
        return subprocess.check_output(['git', *arguments], cwd=ROOT, text=True).strip()
    if git('branch', '--show-current') != 'main' or git('remote', 'get-url', 'origin') != 'https://github.com/SilverCobra-prog/11711-sql-rewriting-project':
        raise ValueError('Repository identity changed; results remain local')
    artifacts = [p for p in (ROOT / 'benchmarks').glob(ARTIFACT_PREFIX + '*') if p.is_file()] + [PUBLIC]
    paths = [str(p.relative_to(ROOT)) for p in artifacts]
    if set(git('diff', '--cached', '--name-only').splitlines()) - set(paths):
        raise ValueError('Unrelated staged changes; results remain local')
    subprocess.run(['git', 'add', '--', *paths], cwd=ROOT, check=True)
    subprocess.run(['git', 'diff', '--cached', '--check'], cwd=ROOT, check=True)
    if git('diff', '--cached', '--name-only'):
        subprocess.run(['git', 'commit', '-m', 'Record Qwen3.5-9B Colab test benchmark: ' + EXPERIMENT], cwd=ROOT, check=True)
    subprocess.run(['git', 'push', 'origin', 'main'], cwd=ROOT, check=True)


def main():
    global WORK, EXPERIMENT, PUBLIC, SNAPSHOT, ARTIFACT_PREFIX
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', default='qwen35-test-a100')
    parser.add_argument('--max-hours', type=float, default=24)
    parser.add_argument('--skip-drive', action='store_true', help='Keep local backups when no Drive API quota project is configured')
    parser.add_argument('--no-push', action='store_true')
    parser.add_argument('--few-shot', action='store_true', help='Monitor and evaluate the separate three-shot run')
    parser.add_argument('--grpo', action='store_true', help='Monitor and evaluate the GRPO-trained test pass')
    parser.add_argument('--skip-local-evaluation', action='store_true',
                        help='Stop after downloading outputs; evaluate later on the machine that measured the baselines')
    args = parser.parse_args()
    if args.few_shot and args.grpo: parser.error('Choose one experiment')
    if args.grpo:
        previous = EXPERIMENT
        import grpo_common
        EXPERIMENT = grpo_common.EXPERIMENT
        WORK = ROOT / 'benchmarks/results' / grpo_common.WORK_NAME
        ARTIFACT_PREFIX = grpo_common.ARTIFACT_PREFIX
        PUBLIC = ROOT / 'benchmarks' / (ARTIFACT_PREFIX + '.status.json')
        SNAPSHOT = SNAPSHOT.replace(previous, EXPERIMENT)
        if args.session == 'qwen35-test-a100': args.session = grpo_common.SESSION
    if args.few_shot:
        previous = EXPERIMENT
        EXPERIMENT = 'qwen35-9b-colab-nf4-three-shot-test-v1'
        WORK = ROOT / 'benchmarks/results/colab-cli-a100-few-shot'
        PUBLIC = ROOT / 'benchmarks/qwen35_9b_colab_three_shot.status.json'
        ARTIFACT_PREFIX = 'qwen35_9b_colab_three_shot'
        SNAPSHOT = SNAPSHOT.replace(previous, EXPERIMENT)
        if args.session == 'qwen35-test-a100': args.session = 'qwen35-three-shot-a100'
    if not 0 < args.max_hours <= 24: parser.error('Hard runtime limit must be at most 24 hours')
    WORK.mkdir(parents=True, exist_ok=True)
    lock = (WORK / 'monitor.lock').open('a')
    lock_exclusive(lock)
    http = get_credentials(provider=AuthProvider.OAUTH2)
    started = time.monotonic(); complete = False; failures = 0; inactive = 0; gpu_released = False
    latest = {}; directory = WORK / 'downloaded-outputs'
    try:
        while time.monotonic() - started < args.max_hours * 3600:
            try:
                archive, rows, complete, active, throughput = backup(args.session)
                failures = 0; inactive = 0 if active else inactive + 1
                drive_error = None; drive_url = None
                try:
                    if args.skip_drive: drive_error = 'quota_project_required; using_local_backups'
                    else: drive_url = upload_drive(http, archive)
                except Exception as error: drive_error = type(error).__name__
                successful = [r for r in rows if r['status'] == 'generated' and r.get('session', {}).get('gpu', '').find('A100') >= 0]
                times = [r['generation_ms'] / 1000 for r in successful]
                outcomes = Counter(r['status'] for r in rows)
                # A persisted intent is not an interrupted outcome while its worker is active.
                newest_session = max((r.get('session', {}).get('started_utc', '') for r in rows), default='')
                in_progress = [r for r in rows if r['status'] == 'generation_interrupted' and
                               r.get('session', {}).get('started_utc', '') == newest_session and
                               'A100' in r.get('session', {}).get('gpu', '')] if active else []
                if in_progress:
                    outcomes['generation_interrupted'] -= len(in_progress)
                    outcomes['generation_in_progress'] += len(in_progress)
                by_engine = {}
                for row in successful:
                    group = by_engine.setdefault(row.get('session', {}).get('engine', 'transformers'), [])
                    group.append(row['generation_ms'] / 1000)
                gpus = Counter(r.get('session', {}).get('gpu', 'unknown') for r in rows if r['status'] == 'generated')
                latest = {'status': 'generation_complete' if complete else 'generating' if active else 'waiting_for_worker',
                    'experiment': EXPERIMENT, 'hardware': (gpus.most_common(1)[0][0] if gpus else 'NVIDIA A100-SXM4-40GB'),
                    'generated_by_gpu': dict(gpus), 'queries': 1121,
                    'unique_requests': 1114, 'saved_attempts': len(rows), 'shot_count': 3 if args.few_shot else 0,
                    **({'grpo_num_generations': 3} if args.grpo else {}),
                    'outcomes': dict(outcomes), 'a100_generated': len(successful),
                    'a100_mean_generation_seconds': sum(times) / len(times) if times else None,
                    'a100_by_engine': {name: {'generated': len(values), 'mean_request_latency_seconds': sum(values) / len(values)}
                                       for name, values in by_engine.items()},
                    'vllm_throughput': throughput,
                    'drive_backup_url': drive_url, 'drive_backup_error': drive_error,
                    'updated_utc': datetime.now(timezone.utc).isoformat()}
                save(PUBLIC, latest); print(json.dumps(latest), flush=True)
                if complete:
                    directory.mkdir(exist_ok=True)
                    with zipfile.ZipFile(archive) as saved:
                        for name in saved.namelist():
                            if not (directory / name).resolve().is_relative_to(directory.resolve()):
                                raise ValueError('Unsafe output archive path')
                        saved.extractall(directory)
                    if args.grpo:
                        # The trained LoRA adapter, written once after training, fetched once here.
                        ContentsClient(state.get_session(args.session)).download(
                            '/content/grpo-adapter.zip', str(WORK / 'grpo-adapter.zip'))
                    break
            except Exception as error:
                # Runtime file URLs contain proxy tokens; never print HTTP exception URLs.
                failures += 1; print('Checkpoint monitor:', type(error).__name__, flush=True)
                # A local network blip looks the same as a dead VM; give up only when the
                # session is gone or failures persist for about 15 minutes.
                try:
                    listed = subprocess.run(CLI + ['sessions'], cwd=ROOT, capture_output=True, text=True, timeout=120)
                except (OSError, subprocess.TimeoutExpired):
                    listed = None
                if listed is not None and listed.returncode == 0 and f'[{args.session}]' not in listed.stdout:
                    raise RuntimeError('Colab session ended; checkpoints saved') from None
                if failures >= 15: raise RuntimeError('Repeated checkpoint failure: ' + type(error).__name__) from None
            maintenance = WORK / 'maintenance.json'
            if maintenance.exists() and datetime.now(timezone.utc) < datetime.fromisoformat(json.loads(maintenance.read_text())['expires_utc']):
                inactive = 0
            if inactive >= 3: raise RuntimeError('Generation worker stopped before completion; checkpoints saved')
            time.sleep(60)
        if not complete: raise TimeoutError('Colab monitor limit reached; partial checkpoints preserved')
    finally:
        for attempt in range(3):
            stopped = subprocess.run(CLI + ['stop', '-s', args.session], cwd=ROOT)
            if stopped.returncode == 0: gpu_released = True; break
            time.sleep(10)
        save(PUBLIC, {**latest, 'gpu_released': gpu_released,
             'status': 'generation_complete' if complete else 'needs_attention'})
    if not gpu_released: raise RuntimeError('GPU cleanup needs attention; local benchmarking not started')
    if args.skip_local_evaluation:
        save(PUBLIC, {**latest, 'gpu_released': True, 'status': 'awaiting_local_evaluation'})
        return
    protocol = 'colab_grpo.py' if args.grpo else 'colab_few_shot.py' if args.few_shot else 'colab_zero_shot.py'
    subprocess.run(['uv', 'run', '--with', 'duckdb==1.4.3', '--with', 'boto3', '--with', 'botocore[crt]',
        '--with', 'tokenizers', 'python', 'scripts/' + protocol,
        'import', '--source', str(directory)], cwd=ROOT, check=True)
    subprocess.run(['uv', 'run', 'scripts/benchmark_stored_heldout.py', '--colab', '--no-push',
        *(['--few-shot'] if args.few_shot else []), *(['--grpo'] if args.grpo else []),
        '--work-dir', 'benchmarks/results/' + EXPERIMENT], cwd=ROOT, check=True)
    save(PUBLIC, {**latest, 'gpu_released': True, 'status': 'local_evaluation_complete'})
    if not args.no_push: publish_results()


if __name__ == '__main__': main()
