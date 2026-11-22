# /// script
# requires-python = ">=3.10"
# dependencies = ["boto3>=1.40", "botocore[crt]>=1.40"]
# ///
"""Upload database snapshots and a checksum manifest to the private sharing bucket."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
BUCKET = 'sql-rewriting-data-617847241307-use2-20261122'
PREFIX = 'datasets/v1/'
MANIFEST = ROOT / 'benchmarks/shared_data.manifest.json'


def sha256(path):
    result = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bucket', default=BUCKET)
    parser.add_argument('--region', default='us-east-2')
    args = parser.parse_args()
    os.environ.setdefault('AWS_SDK_UA_APP_ID', 'AWSSkill-S3')
    client = boto3.Session(region_name=args.region).client('s3', config=Config(
        retries={'mode': 'standard', 'total_max_attempts': 4},
        connect_timeout=10, read_timeout=120,
    ))
    transfer = TransferConfig(max_concurrency=4, multipart_chunksize=16 * 1024 * 1024)
    state_dir = ROOT / 'benchmarks/results/shared-data-upload'
    state_dir.mkdir(parents=True, exist_ok=True)
    status_file = state_dir / 'status.json'
    files = []
    links = []
    for data in sorted((ROOT / 'benchmarks').glob('*/data')):
        if data.parent.name == 'musicbrainz':
            continue
        for path in sorted(data.rglob('*.duckdb')):
            if path.is_file() and not path.is_symlink():
                files.append(path)
        # Preserve shared dataset aliases without duplicating the same database.
        for path in sorted(data.iterdir()):
            if path.is_symlink():
                links.append({'path': str(path.relative_to(ROOT)), 'target': os.readlink(path)})
    entries = []
    try:
        for number, path in enumerate(files, 1):
            if path.with_suffix(path.suffix + '.wal').exists():
                raise ValueError('Database has an active WAL: ' + str(path))
            before = stamp(path)
            digest = sha256(path)
            if stamp(path) != before:
                raise ValueError('Database changed during hashing: ' + str(path))
            relative = str(path.relative_to(ROOT))
            key = PREFIX + relative
            status_file.write_text(json.dumps({'status': 'uploading', 'file': relative,
                'file_number': number, 'files': len(files), 'completed_files': len(entries)}))
            print(f'{number}/{len(files)} {relative} ({before[0]} bytes)', flush=True)
            existing = None
            try:
                existing = client.head_object(Bucket=args.bucket, Key=key)
            except ClientError as error:
                if error.response['Error']['Code'] not in ('404', 'NoSuchKey', 'NotFound'):
                    raise
            if not existing or existing['ContentLength'] != before[0] or existing.get('Metadata', {}).get('sha256') != digest:
                client.upload_file(str(path), args.bucket, key,
                    ExtraArgs={'ServerSideEncryption': 'AES256', 'Metadata': {'sha256': digest}},
                    Config=transfer)
            if stamp(path) != before:
                raise ValueError('Database changed during upload: ' + str(path))
            remote = client.head_object(Bucket=args.bucket, Key=key)
            if remote['ContentLength'] != before[0] or remote.get('Metadata', {}).get('sha256') != digest:
                raise ValueError('Uploaded size/checksum metadata differs: ' + key)
            entries.append({'path': relative, 'key': key, 'bytes': before[0], 'sha256': digest})
        manifest = {'version': 'v1', 'bucket': args.bucket, 'region': args.region,
            'prefix': PREFIX, 'files': entries, 'symlinks': links,
            'scope': 'DuckDB database files; excludes MusicBrainz, source archives, external fixture files and model responses.',
            'total_bytes': sum(row['bytes'] for row in entries)}
        MANIFEST.write_text(json.dumps(manifest, indent=2) + '\n')
        client.upload_file(str(MANIFEST), args.bucket, PREFIX + 'manifest.json',
                           ExtraArgs={'ServerSideEncryption': 'AES256', 'ContentType': 'application/json'})
        with client.get_object(Bucket=args.bucket, Key=PREFIX + 'manifest.json')['Body'] as body:
            if body.read() != MANIFEST.read_bytes():
                raise ValueError('Remote manifest differs')
        status_file.write_text(json.dumps({'status': 'complete', 'files': len(entries),
            'total_bytes': manifest['total_bytes'], 'finished_utc': datetime.now(timezone.utc).isoformat()}))
        print('Upload complete: ' + str(len(entries)) + ' database files', flush=True)
        return 0
    except (ClientError, ValueError) as error:
        status_file.write_text(json.dumps({'status': 'failed', 'completed_files': len(entries), 'error': str(error)}))
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
