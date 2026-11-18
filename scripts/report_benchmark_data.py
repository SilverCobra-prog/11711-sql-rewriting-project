#!/usr/bin/env python3
"""Inventory local data, shared links, and remaining benchmark-specific gaps."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from prepare_benchmark_data import BASE, hash_file
from index_benchmarks import expand_benchmark


def report():
    config = json.loads((BASE/'data_sources.json').read_text())
    downloads = []
    for item in config['downloads']:
        path = BASE/item['path']
        receipt = path.with_name(path.name+'.receipt.json')
        if receipt.exists():
            downloads.append({'id':item['id'],'path':item['path'],**json.loads(receipt.read_text())})
    files = []
    patterns = {'tpch':['*.duckdb'],'tpcds':['*.duckdb'],'dsb':['sf1/*.dat','sf1/*.meta'],
                'job':['csv/*.csv'],'sqlstorm':['stackoverflow/tables/**/*.csv'],
                'musicbrainz':['*.db'],'effi_sql':['base-table-dumps/**/*.sql'],
                'duckdb':['external/**/*']}
    for name, globs in patterns.items():
        for pattern in globs:
            for path in sorted((BASE/name/'data').glob(pattern)):
                if not path.is_file() or path.name.endswith(('.receipt.json','.part')):continue
                files.append({'path':str(path.relative_to(BASE)),'bytes':path.stat().st_size,
                              'sha256':hash_file(path)})
    links = {str(p.relative_to(BASE)):str(p.readlink()) for name in patterns
             for p in (BASE/name/'data').iterdir() if p.is_symlink()}
    status = {
        'tpch':{'status':'available','format':'DuckDB','scale_factor':0.01,'path':'tpch/data/tpch-sf0.01.duckdb'},
        'tpcds':{'status':'available','format':'DuckDB','scale_factor':0.01,'path':'tpcds/data/tpcds-sf0.01.duckdb'},
        'dsb':{'status':'available','format':'pipe-delimited .dat plus correlation .meta','scale_factor':1,'path':'dsb/data/sf1'},
        'job':{'status':'available','format':'CSV','path':'job/data/csv'},
        'sqlstorm':{'status':'available_shared_inputs','path':'sqlstorm/data','stackoverflow_variant':'DBA',
                    'note':'TPC-H, TPC-DS and JOB link to shared local data; engine-specific loading is separate.'},
        'musicbrainz':{'status':'available','format':'SQLite','path':'musicbrainz/data/musicbrainz-cmudb2026.db',
                      'queries':'User Spring 2026 submission: 13 SQL files covering 10 questions.'},
        'effi_sql':{'status':'base_data_available_exact_scale_missing','path':'effi_sql/data/base-table-dumps',
                    'note':'Three public BIRD base databases plus shared small TPC-H. Exact scaled Effi-SQL dumps and TPC-H 3G are not present.'},
        'duckdb':{'status':'development_data_available_full_scale_not_materialized','path':'duckdb/data',
                  'note':'Packaged fixtures, Appian, RealNest, train-services, JSON data and city temperatures downloaded. ClickBench and taxi use one original partition each. Synthetic setups and full-scale variants are not all materialized.'}}
    lock = json.loads((BASE/'sources.lock.json').read_text())
    rows = [json.loads(s) for s in (BASE/'catalog.jsonl').read_text().splitlines()]
    by_path = {i['path']:i for i in lock['files']}
    fixture_root = BASE/'duckdb/data/upstream'

    def support(path,seen):
        if path in seen:return ''
        seen.add(path)
        p = fixture_root/path
        if not p.is_file():return ''
        text = p.read_text(errors='replace')
        for match in list(re.finditer(r'^(?:include|load) (\S+)\s*$',text,re.M)):
            text += '\n'+support(match[1],seen)
        return text

    tasks = []
    for row in rows:
        if row['dataset'] != 'duckdb':continue
        text = expand_benchmark(by_path[row['source_path']])
        seen = set()
        for match in list(re.finditer(r'^(?:include|load) (\S+)\s*$',text,re.M)):
            text += '\n'+support(match[1],seen)
        urls = sorted(set(re.findall(r'https?://[^\s\x27\x22;)]+',text)))
        tasks.append({'id':row['id'],'source_definition':row['source_path'],
                      'data_path':'duckdb/data/upstream','support_files':sorted(seen),
                      'remote_urls':urls,'status':'setup_recipe_available'})
    (BASE/'duckdb/data_requirements.json').write_text(json.dumps({'workloads':tasks},indent=2)+'\n')
    output = {'datasets':status,'downloads':downloads,'files':files,'shared_links':links,
              'note':'available means data files are local, not that every query has been executed.'}
    (BASE/'data_manifest.json').write_text(json.dumps(output,indent=2)+'\n')
    print(json.dumps({name:entry['status'] for name,entry in status.items()},indent=2))
    print(f'Inventoried {len(files)} data files and {len(downloads)} downloaded assets.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify',action='store_true')
    args = parser.parse_args()
    if args.verify:
        manifest = json.loads((BASE/'data_manifest.json').read_text())
        for item in [*manifest['downloads'],*manifest['files']]:
            path = BASE/item['path']
            assert path.is_file() and path.stat().st_size == item['bytes'],path
            assert hash_file(path) == item['sha256'],path
        for path,target in manifest['shared_links'].items():
            link = BASE/path
            assert link.is_symlink() and str(link.readlink()) == target and link.exists(),link
        print('Verified all inventoried data files, downloads and shared links.')
    else:report()


if __name__ == '__main__':main()
