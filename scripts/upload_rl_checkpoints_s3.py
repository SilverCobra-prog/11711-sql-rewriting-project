"""Upload only the four explicitly approved RL checkpoints and JSON manifests.

Excludes raw logs, database fixtures, model caches, and unrelated Modal volumes.
The destination and account were explicitly selected by the user.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import threading

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'benchmarks/results/ministral-base-iterative-grpo-golden-v3-downloaded'
BUCKET = 'sql-rewriting-data-617847241307-use2-20261122'
PREFIX = 'archives/ministral-rl-checkpoint185-20261206'
REGION = 'us-east-2'


def aws(*args):
    return subprocess.run(['aws', *args, '--profile', 'default', '--region', REGION],
                          capture_output=True, text=True, check=True)


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save(path, value):
    temp = path.with_suffix('.part')
    temp.write_text(json.dumps(value, indent=2) + '\n'); temp.replace(path)


def main():
    identity = json.loads(aws('sts', 'get-caller-identity').stdout)
    assert identity['Account'] == '617847241307'
    aws('s3api', 'head-bucket', '--bucket', BUCKET, '--expected-bucket-owner', '617847241307')
    files = []
    for count in (200, 400, 600, 740):
        directory = SOURCE / f'queries-{count:06d}'
        receipt = json.loads((directory / 'download_complete.json').read_text())
        for item in receipt['files']:
            path = directory / item['path']
            assert path.stat().st_size == item['bytes']
            assert sha256(path) == item['sha256']
            files.append({'local_path': str(path), 'key': f'{PREFIX}/checkpoints/queries-{count:06d}/{item["path"]}',
                          'bytes': item['bytes'], 'sha256': item['sha256']})
        for name in ('trained_queries.json', 'download_complete.json'):
            path = directory / name
            files.append({'local_path': str(path), 'key': f'{PREFIX}/checkpoints/queries-{count:06d}/{name}',
                          'bytes': path.stat().st_size, 'sha256': sha256(path)})
    # Checkpoint 0 was not a saved RL adapter: preserve its exact reconstruction identity.
    initial = SOURCE / 'initial-policy.json'
    save(initial, {'checkpoint': 0, 'separate_rl_checkpoint_saved': False,
                   'model': 'mistralai/Ministral-3-14B-Instruct-2512-BF16',
                   'revision': 'e4cc03482199411cf0051723b3303e2c6a93c8b6',
                   'base_weights_source': 'https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-BF16/tree/e4cc03482199411cf0051723b3303e2c6a93c8b6',
                   'lora_rank': 16, 'lora_alpha': 32, 'lora_dropout': 0, 'seed': 0,
                   'initial_adapter_delta': 'zero', 'base_weights_in_this_upload': False})
    manifests = [('initial-policy.json', initial), ('final_checkpoint.json', SOURCE / 'final_checkpoint.json'),
                 ('RL_CHECKPOINT_185.md', ROOT / 'RL_CHECKPOINT_185.md')]
    split = ROOT / 'benchmarks/splits/v8'
    manifests += [(f'dataset-v8/{p.name}', p) for p in split.glob('*.indices.json')]
    manifests += [(f'dataset-v8/{name}', split / name) for name in ('summary.json', 'rl_training_cutoff.json')]
    for name, path in manifests:
        files.append({'local_path': str(path), 'key': f'{PREFIX}/manifests/{name}',
                      'bytes': path.stat().st_size, 'sha256': sha256(path)})
    status_path = SOURCE / 's3_upload_status.json'
    status = json.loads(status_path.read_text()) if status_path.exists() else {'uploaded': {}}
    save(SOURCE / 's3_upload_manifest.json', {'bucket': BUCKET, 'prefix': PREFIX, 'files': files,
                                          'scope': '200/400/600/740-query checkpoints and manifests only'})
    print(f'Uploading {len(files)} approved files / {sum(f["bytes"] for f in files)} bytes', flush=True)
    lock = threading.Lock()
    def upload(item):
        key = item['key']
        if key in status['uploaded']:
            return
        aws('s3', 'cp', item['local_path'], f's3://{BUCKET}/{key}', '--no-progress', '--only-show-errors',
            '--checksum-algorithm', 'SHA256', '--metadata', f'sha256={item["sha256"]}', '--sse', 'AES256')
        meta = json.loads(aws('s3api', 'head-object', '--bucket', BUCKET, '--key', key).stdout)
        assert meta['ContentLength'] == item['bytes']
        assert meta['Metadata']['sha256'] == item['sha256']
        with lock:
            status['uploaded'][key] = {'bytes': item['bytes'], 'sha256': item['sha256'], 'etag': meta['ETag']}
            save(status_path, status)
            print(f'Verified {len(status["uploaded"])}/{len(files)}: {key}', flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(upload, sorted(files, key=lambda f:f['bytes'], reverse=True)))
    index = SOURCE / 's3_upload_manifest.json'
    aws('s3', 'cp', str(index), f's3://{BUCKET}/{PREFIX}/upload-manifest.json',
        '--no-progress', '--only-show-errors', '--checksum-algorithm', 'SHA256', '--sse', 'AES256')
    status.update(complete=True, bucket=BUCKET, prefix=PREFIX, verified_files=len(files),
                  bytes=sum(f['bytes'] for f in files))
    save(status_path, status)
    print('UPLOAD COMPLETE: all approved checkpoint objects and manifests verified.', flush=True)


if __name__ == '__main__':
    main()
