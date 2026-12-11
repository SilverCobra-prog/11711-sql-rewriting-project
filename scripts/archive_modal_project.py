"""Archive completed SQL-project Modal files locally, with hashes and deduplication."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import modal

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / 'benchmarks/results/modal-final-archive'
VOLUMES = ['sql-rewriting-iterative-grpo-artifacts', 'sql-rewrite-ministral-models',
           'sql-rewriting-hf-cache', 'sql-rewriting-grpo-golden-data', 'sql-grpo-aws200-a100-20261201']


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    manifest_path = DEST / 'archive_manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {'files': {}, 'skipped': []}
    by_hash = {r['sha256']: DEST / r['local_path'] for r in manifest['files'].values()}
    reuse = {}
    downloaded = ROOT / 'benchmarks/results/ministral-base-iterative-grpo-golden-v3-downloaded'
    for receipt_path in downloaded.glob('queries-*/download_complete.json'):
        receipt = json.loads(receipt_path.read_text())
        for row in receipt['files']:
            relative = Path(row['path']).relative_to('checkpoint')
            remote = receipt['remote_checkpoint'].rstrip('/') + '/' + relative.as_posix()
            reuse[remote] = (receipt_path.parent / row['path'], row['sha256'])
    lock = threading.Lock()
    last = [0]
    def save(force=False):
        if force or time.monotonic() - last[0] > 10:
            temp = manifest_path.with_suffix('.part')
            temp.write_text(json.dumps(manifest, indent=2) + '\n'); temp.replace(manifest_path)
            last[0] = time.monotonic()
    for name in VOLUMES:
        volume = modal.Volume.from_name(name)
        inventory = json.loads((DEST / (name + '.inventory.json')).read_text())
        rows = [r for r in inventory if r['type'] == '1']
        def fetch(row):
            remote = row['path']; key = name + '/' + remote
            target = DEST / 'volumes' / name / remote
            with lock:
                if key in manifest['files']:
                    prior = manifest['files'][key]
                    if target.exists() and target.stat().st_size == row['bytes']:
                        return
                if remote.endswith('.incomplete'):
                    skipped = {'volume': name, 'path': remote, 'bytes': row['bytes'],
                               'reason': 'unfinished duplicate base-model download; complete model shards are archived'}
                    if skipped not in manifest['skipped']: manifest['skipped'].append(skipped)
                    return
            target.parent.mkdir(parents=True, exist_ok=True)
            expected_hash = Path(remote).name
            with lock:
                alias = by_hash.get(expected_hash) if len(expected_hash) == 64 else None
            source = None
            sha = None
            if name == VOLUMES[0] and remote in reuse:
                candidate, expected = reuse[remote]
                if candidate.exists() and candidate.stat().st_size == row['bytes'] and digest(candidate) == expected:
                    source, sha = candidate, expected
            elif alias and alias.exists() and alias.stat().st_size == row['bytes']:
                source, sha = alias, expected_hash
            if source is not None:
                if not target.exists(): os.link(source, target)
            else:
                if not target.exists() or target.stat().st_size != row['bytes']:
                    part = target.with_suffix(target.suffix + '.part')
                    with part.open('wb') as stream:
                        volume.read_file_into_fileobj(remote, stream)
                    if part.stat().st_size != row['bytes']: raise ValueError(f'Incomplete download: {key}')
                    part.replace(target)
                sha = digest(target)
            with lock:
                manifest['files'][key] = {'volume': name, 'remote_path': remote,
                    'local_path': str(target.relative_to(DEST)), 'bytes': row['bytes'], 'sha256': sha,
                    'reused_local_copy': source is not None}
                by_hash[sha] = target
                save()
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(fetch, sorted(rows, key=lambda r:r['bytes'])))
        with lock: save(True)
        print(f'Archived {name}: {len(rows)} inventory files', flush=True)
    manifest['complete'] = True
    manifest['completed_unix'] = time.time()
    with lock: save(True)
    print('All completed project volume files archived and SHA-256 recorded.', flush=True)


if __name__ == '__main__':
    main()
