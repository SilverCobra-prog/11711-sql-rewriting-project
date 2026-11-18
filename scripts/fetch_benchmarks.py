#!/usr/bin/env python3
"""Download pinned benchmark sources using only Python's standard library."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shutil
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / 'benchmarks' / 'sources.lock.json'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def download(item):
    target = ROOT / 'benchmarks' / item['path']
    if target.exists():
        data = target.read_bytes()
        if item.get('sha256') == digest(data):
            return item
    if item.get('local_path'):
        source = Path(item['local_path']).expanduser()
        data = source.read_bytes()
        if digest(data) != item['sha256']:
            raise ValueError(f'Local source changed: {source}')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        return item
    for attempt in range(5):
        try:
            request = urllib.request.Request(item['url'], headers={'User-Agent': 'sql-rewriting-benchmark-collector/1.0'})
            with urllib.request.urlopen(request, timeout=90) as response:
                data = response.read()
            if not data and item['kind'] in ('query', 'template', 'pairs', 'definition'):
                raise ValueError(f'Empty query download: {item["url"]}')
            checksum = digest(data)
            if item.get('sha256') and checksum != item['sha256']:
                raise ValueError(f'Checksum mismatch: {target}')
            if target.exists() and not item.get('sha256') and target.read_bytes() != data:
                raise ValueError(f'Refusing to overwrite modified file: {target}')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return {**item, 'sha256': checksum, 'bytes': len(data)}
        except (urllib.error.URLError, TimeoutError):
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true', help='Verify all downloaded source checksums offline')
    parser.add_argument('--workers', type=int, default=16)
    args = parser.parse_args()
    lock = json.loads(LOCK.read_text())
    if args.verify:
        errors = []
        for item in lock['files']:
            path = ROOT / 'benchmarks' / item['path']
            if not path.is_file() or digest(path.read_bytes()) != item.get('sha256'):
                errors.append(item['path'])
        if errors:
            raise SystemExit('Missing/modified source files:\n' + '\n'.join(errors))
        print(f'Verified {len(lock["files"]):,} source files.')
        return
    completed = []
    errors = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(download, item): item for item in lock['files']}
            for i, future in enumerate(concurrent.futures.as_completed(futures), 1):
                try:
                    completed.append(future.result())
                except Exception as error:
                    errors.append(f'{futures[future]["path"]}: {error}')
                if i % 250 == 0:
                    print(f'Processed {i:,}/{len(lock["files"]):,}', flush=True)
    finally:
        # Preserve completed checksums if a later request fails; reruns can resume.
        by_path = {item['path']: item for item in completed}
        lock['files'] = [by_path.get(item['path'], item) for item in lock['files']]
        LOCK.write_text(json.dumps(lock, indent=2) + '\n')
    if errors:
        raise SystemExit('Download failures:\n' + '\n'.join(errors))
    print(f'Downloaded/verified {len(completed):,} source files.')


if __name__ == '__main__':
    main()
