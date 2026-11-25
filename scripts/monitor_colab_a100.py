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
import requests

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / 'benchmarks/results/colab-cli-a100'
EXPERIMENT = 'qwen35-9b-colab-nf4-test-v1'
PUBLIC = ROOT / 'benchmarks/qwen35_9b_colab_a100.status.json'
CLI = ['uvx', '--from', 'google-colab-cli', 'colab', '--auth', 'oauth2']


def save(path, value):
    part = path.with_suffix(path.suffix + '.part')
    part.write_text(json.dumps(value, indent=2) + '\n'); part.replace(path)


def backup(session):
    # The official file API is independent of the busy notebook kernel and
    # avoids SSH's one-connection limit. Download only changed checkpoint files.
    saved_session = state.get_session(session)
    client = ContentsClient(saved_session)
    remote = '/content/' + EXPERIMENT
    mirror = WORK / 'remote-mirror'; mirror.mkdir(exist_ok=True)
    cache_path = WORK / 'mirror-index.json'
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    entries = client.list_dir(remote)['content']
    selected = [(item, '') for item in entries if item['type'] == 'file' and item['name'].endswith(('.jsonl', '.json'))]
    selected.extend((item, 'responses/') for item in client.list_dir(remote + '/responses')['content']
                    if item['type'] == 'file' and item['name'].endswith('.json'))
    for item, prefix in selected:
        name = item['name']
        if Path(name).name != name: raise ValueError('Unsafe checkpoint name')
        relative = prefix + name; target = mirror / relative
        if cache.get(relative) == item.get('last_modified') and target.exists(): continue
        target.parent.mkdir(exist_ok=True)
        temporary = target.with_suffix(target.suffix + '.part')
        client.download(remote + '/' + relative, str(temporary)); temporary.replace(target)
        cache[relative] = item.get('last_modified')
    save(cache_path, cache)
    # The CLI's kernel is busy while waiting for the generation subprocess.
    response = requests.get(client.base_url + '/api/kernels/' + saved_session.kernel_id,
        params={'authuser': '0', 'colab-runtime-proxy-token': client.token}, timeout=30)
    response.raise_for_status()
    active = response.json().get('execution_state') == 'busy'
    part = WORK / 'latest-checkpoints.zip.part'
    with zipfile.ZipFile(part, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(mirror.rglob('*')):
            if path.is_file() and not path.name.endswith('.part'): archive.write(path, path.relative_to(mirror))
        archive.writestr('_cloud_process.json', json.dumps({'worker_active': active}))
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
    path = WORK / 'latest-checkpoints.zip'; part.replace(path)
    return path, rows, complete, worker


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', default='qwen35-test-a100')
    parser.add_argument('--max-hours', type=float, default=24)
    parser.add_argument('--skip-drive', action='store_true', help='Keep local backups when no Drive API quota project is configured')
    args = parser.parse_args()
    if not 0 < args.max_hours <= 24: parser.error('Hard runtime limit must be at most 24 hours')
    WORK.mkdir(parents=True, exist_ok=True)
    http = get_credentials(provider=AuthProvider.OAUTH2)
    started = time.monotonic(); complete = False; failures = 0; inactive = 0; gpu_released = False
    latest = {}; directory = WORK / 'downloaded-outputs'
    try:
        while time.monotonic() - started < args.max_hours * 3600:
            try:
                archive, rows, complete, active = backup(args.session)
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
                in_progress = [r for r in rows if r['status'] == 'generation_interrupted' and
                               'A100' in r.get('session', {}).get('gpu', '')] if active else []
                if in_progress:
                    outcomes['generation_interrupted'] -= 1; outcomes['generation_in_progress'] += 1
                latest = {'status': 'generation_complete' if complete else 'generating' if active else 'waiting_for_worker',
                    'experiment': EXPERIMENT, 'hardware': 'NVIDIA A100-SXM4-40GB', 'queries': 1121,
                    'unique_requests': 1114, 'saved_attempts': len(rows),
                    'outcomes': dict(outcomes), 'a100_generated': len(successful),
                    'a100_mean_generation_seconds': sum(times) / len(times) if times else None,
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
                    break
            except Exception as error:
                # Runtime file URLs contain proxy tokens; never print HTTP exception URLs.
                failures += 1; print('Checkpoint monitor:', type(error).__name__, flush=True)
                if failures >= 3: raise RuntimeError('Repeated checkpoint failure: ' + type(error).__name__) from None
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
    subprocess.run(['uv', 'run', '--with', 'duckdb==1.4.3', '--with', 'boto3', '--with', 'botocore[crt]',
        '--with', 'tokenizers', 'python', 'scripts/colab_zero_shot.py', 'import', '--source', str(directory)], cwd=ROOT, check=True)
    subprocess.run(['uv', 'run', 'scripts/benchmark_stored_heldout.py', '--colab', '--no-push',
        '--work-dir', 'benchmarks/results/' + EXPERIMENT], cwd=ROOT, check=True)


if __name__ == '__main__': main()
