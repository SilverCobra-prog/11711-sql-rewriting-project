"""Verify the shared database snapshot and restore missing directory aliases."""
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    manifest = json.loads((ROOT / 'benchmarks/shared_data.manifest.json').read_text())
    for row in manifest['files']:
        path = ROOT / row['path']
        if not path.is_file() or path.stat().st_size != row['bytes']:
            raise ValueError('Missing or incomplete database: ' + row['path'])
        result = hashlib.sha256()
        with path.open('rb') as source:
            for block in iter(lambda: source.read(8 * 1024 * 1024), b''):
                result.update(block)
        if result.hexdigest() != row['sha256']:
            raise ValueError('Database checksum differs: ' + row['path'])
        print('Verified ' + row['path'], flush=True)
    for row in manifest['symlinks']:
        path = ROOT / row['path']
        if path.is_symlink() and os.readlink(path) == row['target']:
            continue
        if path.exists() or path.is_symlink():
            raise ValueError('Conflicting dataset alias: ' + row['path'])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(row['target'], target_is_directory=True)
    print('All database files verified and aliases restored.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
