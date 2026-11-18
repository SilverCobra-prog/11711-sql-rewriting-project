#!/usr/bin/env python3
"""Download benchmark databases beside their query sets; generate small TPC data."""
import argparse
import concurrent.futures
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'benchmarks'
CONFIG = BASE / 'data_sources.json'


def hash_file(path, algorithm='sha256'):
    h = hashlib.new(algorithm)
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(4 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def ranged_download(item, target, partial, receipt):
    """Resume a large immutable archive using bounded concurrent HTTP ranges."""
    with urllib.request.urlopen(urllib.request.Request(item['url'], method='HEAD'), timeout=120) as r:
        total = int(r.headers['Content-Length'])
        metadata = {'etag':r.headers.get('ETag'), 'last_modified':r.headers.get('Last-Modified')}
    start = partial.stat().st_size if partial.exists() else 0
    if start > total: raise ValueError('Partial download exceeds upstream size')
    width = max(1, (total - start + item['segments'] - 1) // item['segments'])
    ranges = [(a,min(a + width - 1,total - 1)) for a in range(start,total,width)]

    def segment(bounds):
        a,b = bounds
        path = partial.with_name(partial.name + f'.range-{a}-{b}')
        if path.exists() and path.stat().st_size == b - a + 1: return path
        for attempt in range(5):
            try:
                request = urllib.request.Request(item['url'],headers={'Range':f'bytes={a}-{b}'})
                with urllib.request.urlopen(request,timeout=120) as r, path.open('wb') as f:
                    if r.status != 206 or not r.headers.get('Content-Range','').startswith(f'bytes {a}-{b}/'):
                        raise ValueError('Server did not honor the requested byte range')
                    shutil.copyfileobj(r,f,4 * 1024 * 1024)
                if path.stat().st_size != b - a + 1: raise IOError('Truncated range')
                print(f'{item["id"]}: completed range {a:,}-{b:,}',flush=True)
                return path
            except Exception:
                if attempt == 4: raise
                time.sleep(2 ** attempt)
    with concurrent.futures.ThreadPoolExecutor(max_workers=item['segments']) as pool:
        pieces = list(pool.map(segment,ranges))
    with partial.open('ab') as f:
        for piece in pieces:
            with piece.open('rb') as source:shutil.copyfileobj(source,f,4 * 1024 * 1024)
    assert partial.stat().st_size == total
    metadata.update(url=item['url'],bytes=total,sha256=hash_file(partial))
    partial.replace(target)
    receipt.write_text(json.dumps(metadata,indent=2)+'\n')
    for piece in pieces:piece.unlink()
    print(f'Downloaded {item["id"]}: {total:,} bytes',flush=True)


def download(item):
    target = BASE / item['path']
    receipt = target.with_name(target.name + '.receipt.json')
    if target.exists() and receipt.exists():
        info = json.loads(receipt.read_text())
        if target.stat().st_size == info['bytes'] and hash_file(target) == info['sha256']:
            print(f'Reusing {item["id"]}', flush=True)
            return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + '.part')
    if item.get('segments', 1) > 1:
        return ranged_download(item,target,partial,receipt)
    for attempt in range(5):
        try:
            start = partial.stat().st_size if partial.exists() else 0
            headers = {'User-Agent':'sql-rewriting-data-collector/1.0'}
            headers.update(item.get('request_headers', {}))
            if start: headers['Range'] = f'bytes={start}-'
            with urllib.request.urlopen(urllib.request.Request(item['url'],headers=headers),timeout=120) as r:
                append = start and r.status == 206
                received = start if append else 0
                length = r.headers.get('Content-Length')
                expected = received + int(length) if length else None
                last = received
                with partial.open('ab' if append else 'wb') as output:
                    while chunk := r.read(4 * 1024 * 1024):
                        output.write(chunk)
                        received += len(chunk)
                        if received - last >= 128 * 1024 * 1024:
                            print(f'{item["id"]}: {received / 1024**2:.0f} MiB',flush=True)
                            last = received
                if expected and received != expected:
                    raise IOError(f'Truncated response: {received}/{expected}')
                if item.get('expected_bytes') and received != item['expected_bytes']:
                    raise IOError(f'Unexpected asset size: {received}/{item["expected_bytes"]}')
                metadata = {'url':item['url'],'bytes':received,'sha256':hash_file(partial),
                            'etag':r.headers.get('ETag'),'last_modified':r.headers.get('Last-Modified')}
            if item.get('md5') and hash_file(partial,'md5') != item['md5']:
                raise ValueError(f'Upstream MD5 mismatch for {target}')
            partial.replace(target)
            receipt.write_text(json.dumps(metadata,indent=2)+'\n')
            print(f'Downloaded {item["id"]}: {received:,} bytes',flush=True)
            return
        except Exception:
            if attempt == 4: raise
            time.sleep(2 ** attempt)


def extract(item):
    target = BASE / item['path']
    if 'extract_to' not in item: return
    directory = BASE / item['extract_to']
    marker = directory / '.extracted.json'
    checksum = hash_file(target)
    if marker.exists() and json.loads(marker.read_text())['archive_sha256'] == checksum:
        return
    directory.mkdir(parents=True,exist_ok=True)
    if item['path'].endswith('.tar.gz') or item['path'].endswith('.tgz'):
        with tarfile.open(target) as archive:
            members = archive.getmembers()
            if item.get('keep_top_level'):
                members = [m for m in members if len(Path(m.name).parts) > 1
                           and Path(m.name).parts[1] in item['keep_top_level']]
                for member in members:
                    member.name = '/'.join(Path(member.name).parts[1:])
            archive.extractall(directory,members=members,filter='data')
    elif item['path'].endswith('.zip'):
        with zipfile.ZipFile(target) as archive:
            for member in archive.infolist():
                parts = Path(member.filename).parts
                if len(parts) < 3 or parts[0] == '__MACOSX' or member.is_dir():continue
                if parts[1] not in item['keep_databases']:continue
                output = directory.joinpath(*parts[1:])
                if not output.resolve().is_relative_to(directory.resolve()):
                    raise ValueError('Archive contains an unsafe path')
                output.parent.mkdir(parents=True,exist_ok=True)
                with archive.open(member) as source, output.open('wb') as dest:
                    shutil.copyfileobj(source,dest)
    else:
        raise ValueError('Unsupported archive type')
    marker.write_text(json.dumps({'archive_sha256':checksum})+'\n')
    print(f'Extracted {item["id"]}',flush=True)


def generate(name, sf):
    directory = BASE / name / 'data'
    directory.mkdir(parents=True,exist_ok=True)
    db = directory / f'{name}-sf{sf:g}.duckdb'
    metadata_path = db.with_suffix('.json')
    if db.exists() and metadata_path.exists():
        if hash_file(db) != json.loads(metadata_path.read_text())['sha256']:
            raise ValueError(f'Generated database changed: {db}')
        return
    if db.exists(): raise ValueError(f'Refusing to replace existing database: {db}')
    extension, call = ('tpch','dbgen') if name == 'tpch' else ('tpcds','dsdgen')
    staging = db.with_suffix('.building.duckdb')
    if staging.exists():raise ValueError(f'Incomplete generation exists: {staging}')
    sql = f"SET memory_limit='2GB'; SET threads=4; INSTALL {extension}; LOAD {extension}; CALL {call}(sf={sf}); CHECKPOINT;"
    subprocess.run(['duckdb',str(staging),'-c',sql],check=True)
    counts = subprocess.check_output(['duckdb',str(staging),'-json','-c',
        'SELECT table_name, estimated_size FROM duckdb_tables() ORDER BY table_name;'],text=True)
    counts = json.loads(counts)
    assert counts and all(t['estimated_size'] > 0 for t in counts), counts
    staging.replace(db)
    version = subprocess.check_output(['duckdb','--version'],text=True).strip()
    metadata_path.write_text(json.dumps({'generator':extension,'duckdb_version':version,
        'scale_factor':sf,'command':sql,'tables':counts,'sha256':hash_file(db)},indent=2)+'\n')
    print(f'Generated {db.relative_to(ROOT)}',flush=True)


def generate_dsb():
    """Build Microsoft's generator and generate ALL tables to retain correlations."""
    directory = BASE/'dsb/data/sf1'
    if (directory/'generation.json').exists():
        metadata = json.loads((directory/'generation.json').read_text())
        for item in metadata['files']:
            if hash_file(directory/item['name']) != item['sha256']:
                raise ValueError('Existing DSB data differs from its generation manifest')
        return
    source = next((BASE/'dsb/data/source').glob('dsb-*'))/'code/tools'
    flags = '-g -Wall -fcommon'
    if sys.platform == 'darwin':
        # Portable header replacements; patches are retained under scripts/patches.
        config = source/'config.h'
        config.write_text(config.read_text().replace('#define USE_VALUES_H','#define USE_LIMITS_H'))
        for file in source.glob('*.c'):
            text = file.read_text()
            if '#include <malloc.h>' in text:
                file.write_text(text.replace('#include <malloc.h>','#include <stdlib.h>'))
        flags += ' -DMAXINT=INT_MAX -Wno-error=implicit-function-declaration -Wno-error=implicit-int'
    log = BASE/'dsb/data/build.log'
    with log.open('w') as output:
        subprocess.run(['make','-j4','dsdgen','LINUX_CFLAGS='+flags],cwd=source,
                       stdout=output,stderr=subprocess.STDOUT,check=True)
    if directory.exists() and any(directory.iterdir()):
        raise ValueError('DSB output already exists without a completion manifest')
    directory.mkdir(parents=True,exist_ok=True)
    command = ['./dsdgen','-scale','1','-dir',str(directory),'-terminate','N','-quiet','Y']
    subprocess.run(command,cwd=source,check=True)
    data = sorted([*directory.glob('*.dat'), *directory.glob('*.meta')])
    assert len([p for p in directory.glob('*.dat') if p.stem != 'dbgen_version']) == 24
    (directory/'generation.json').write_text(json.dumps({'scale_factor':1,'command':command,
        'source_revision':'ec9a156ceee923db1114cbe388f6183b53d49787',
        'build_flags':flags,'files':[{'name':p.name,'bytes':p.stat().st_size,'sha256':hash_file(p)} for p in data]},indent=2)+'\n')


def links():
    mapping = {'sqlstorm':{'tpch':'tpch/data','tpcds':'tpcds/data','job':'job/data'},
               'duckdb':{'tpch':'tpch/data','tpcds':'tpcds/data','job':'job/data','stackoverflow':'sqlstorm/data/stackoverflow'},
               'effi_sql':{'tpch':'tpch/data'}}
    for dataset, entries in mapping.items():
        folder = BASE/dataset/'data';folder.mkdir(parents=True,exist_ok=True)
        for label, source in entries.items():
            link = folder/label
            relative = os.path.relpath(BASE/source,folder)
            if not link.exists() and not link.is_symlink():link.symlink_to(relative,target_is_directory=True)


def musicbrainz():
    item = json.loads(CONFIG.read_text())['musicbrainz']
    target = BASE/item['path']
    metadata = json.loads((BASE/'musicbrainz/database.json').read_text())
    if target.exists():
        if hash_file(target) != metadata['sha256']:
            raise ValueError('Existing MusicBrainz database differs from its recorded checksum')
        return
    target.parent.mkdir(parents=True,exist_ok=True)
    source = Path(item['local_source']).expanduser()
    if source.exists():
        if hash_file(source) != metadata['sha256']:raise ValueError('Local source database changed')
        shutil.copy2(source,target)
    else:
        path = item['path'] + '.gz'
        download({'id':'musicbrainz_spring2026','path':path,'url':item['download_url'],
                  'md5':item['compressed_md5']})
        staging = target.with_name(target.name+'.part')
        with gzip.open(BASE/path,'rb') as src, staging.open('wb') as dst:
            shutil.copyfileobj(src,dst,4 * 1024 * 1024)
        if hash_file(staging) != metadata['sha256']:
            raise ValueError('Public database differs from the homework database snapshot')
        staging.replace(target)
    print('Prepared Spring 2026 MusicBrainz database',flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--download',action='store_true')
    parser.add_argument('--extract',action='store_true')
    parser.add_argument('--generate',action='store_true')
    parser.add_argument('--dsb',action='store_true',help='Build DSB and generate its minimum SF1 dataset')
    parser.add_argument('--musicbrainz',action='store_true',help='Copy the homework database, or download its matching public snapshot')
    parser.add_argument('--verify',action='store_true')
    parser.add_argument('--only',nargs='+')
    parser.add_argument('--sf',type=float,default=0.01)
    args = parser.parse_args()
    if args.sf <= 0: parser.error('--sf must be positive')
    items = json.loads(CONFIG.read_text())['downloads']
    if args.only:items=[i for i in items if i['id'] in args.only]
    if args.download:
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(download,items))
    if args.extract:
        for item in items:extract(item)
    if args.generate:
        for name in ['tpch','tpcds']:generate(name,args.sf)
    if args.dsb:generate_dsb()
    if args.musicbrainz:musicbrainz()
    if args.verify:
        for item in items:
            path = BASE/item['path']; receipt=path.with_name(path.name+'.receipt.json')
            info=json.loads(receipt.read_text())
            assert hash_file(path)==info['sha256'],path
        print(f'Verified {len(items)} downloaded archives/assets')
    links()


if __name__=='__main__':main()
