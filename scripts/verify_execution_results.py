#!/usr/bin/env python3
"""Verify the execution CSV against its source files, catalog, and run summary."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'benchmarks'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',default='benchmarks/execution_results.csv')
    parser.add_argument('--checkpoint',default='benchmarks/results/all-query-execution/checkpoint.jsonl')
    args=parser.parse_args()
    csv.field_size_limit(sys.maxsize)
    path=ROOT/args.csv
    with path.open(newline='',encoding='utf-8') as source:
        reader=csv.DictReader(source);headers=reader.fieldnames;rows=list(reader)
    catalog=[json.loads(line) for line in (BASE/'catalog.jsonl').read_text().splitlines()]
    expected=[]
    for row in catalog:
        expected.append((row['dataset'],row['id'],'original',row['path']))
        if row.get('reference_path'):
            expected.append((row['dataset'],row['id'],'reference',row['reference_path']))
    assert len(rows)==len(expected)==6384,(len(rows),len(expected))
    assert len({(r['dataset'],r['query_id'],r['role']) for r in rows})==len(rows)
    assert [int(row['query_index']) for row in rows]==list(range(1,len(rows)+1))
    assert all(None not in row for row in rows),'A row has surplus CSV columns'
    for row,entry in zip(rows,expected):
        assert (row['dataset'],row['query_id'],row['role'],row['source_path'])==entry,entry
        source=BASE/row['source_path']
        assert row['source_sha256']==sha(source),source
        assert row['source_sql']==source.read_text(),source
        assert row['executed_sha256']==hashlib.sha256(row['executed_sql'].encode()).hexdigest(),entry
        assert row['status'] in ('ok','error','timeout'),entry
        assert row['duckdb_version']=='1.4.3',entry
        for field in ('runtime_ms','setup_ms'):
            if row[field]:assert math.isfinite(float(row[field])) and float(row[field])>=0,(entry,field)
        if row['status']=='ok':
            assert row['query_status']=='ok' and row['phase']=='query',entry
            assert row['runtime_ms'] and int(row['rows_returned'])>=0 and int(row['statements'])>=1,entry
            assert not row['error'],entry
        if row['status']=='error':assert row['error'],entry
    summary=json.loads(path.with_suffix('.summary.json').read_text())
    assert summary['csv_sha256']==sha(path)
    assert summary['status']==dict(Counter(row['status'] for row in rows))
    assert summary['queries']==len(rows)
    run=json.loads(path.with_suffix('.run.json').read_text())
    assert run['queries']==len(rows) and run['warmup']==0 and run['repeats']==1
    assert run['catalog_sha256']==sha(BASE/'catalog.jsonl')
    assert run['runner_sha256']==sha(ROOT/'scripts/execute_all_queries.py')
    checkpoint=ROOT/args.checkpoint
    if checkpoint.exists():
        observations={r['query_index']:r for r in map(json.loads,checkpoint.read_text().splitlines())}
        assert len(observations)==len(rows)
        for row in rows:
            observation=observations[int(row['query_index'])]
            for field in headers:
                value=observation.get(field,'')
                assert row[field]==('' if value is None else str(value)),(row['query_index'],field)
    print(f'Verified {len(rows):,} complete, uniquely indexed CSV records, SQL contents, checksums, statuses, and summary counts.')
    print(json.dumps(summary['status'],indent=2))


if __name__=='__main__':main()
