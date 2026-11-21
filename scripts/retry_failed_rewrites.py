# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3", "boto3>=1.40", "botocore[crt]>=1.40"]
# ///
"""Retry invalid generations separately, benchmark recovered SQL, and merge outcomes."""
import argparse
from collections import Counter
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import signal
import sys
import threading
import time

from benchmark_duckdb import BASE,checksum
from blind_rewrite_pass import generate,read_jsonl,digest
from query_diagnostics import save
from stream_blind_rewrites import StreamingBenchmark


def prepare_retry(parent,directory):
    if (directory/'prepare.json').exists():return
    parent_meta=json.loads((parent/'prepare.json').read_text())
    for name in ('inputs.jsonl','requests.jsonl'):
        if checksum(parent/name)!=parent_meta[name+'_sha256']:raise ValueError('Parent manifest changed')
    requests={r['request_key']:r for r in read_jsonl(parent/'requests.jsonl')}
    selected=[];retry_requests={};parent_hashes={}
    for row in read_jsonl(parent/'inputs.jsonl'):
        key=row['request_key'];response_file=parent/'responses'/(key+'.json')
        if not response_file.exists():raise ValueError('Initial generation is not complete')
        response=json.loads(response_file.read_text())
        if response['input_sha256']!=row['input_sha256']:raise ValueError('Parent response input changed')
        if response['status']=='generated':continue
        # Exactly the same SQL and instructions, with slight sampling variation.
        request=json.loads(json.dumps(requests[key]['request']))
        request['inferenceConfig']['temperature']=0.2
        new_key=digest(json.dumps(request,sort_keys=True))
        retry_requests[new_key]={**requests[key],'request_key':new_key,'request':request}
        selected.append({**row,'initial_request_key':key,'request_key':new_key})
        parent_hashes[key]=checksum(response_file)
    if not selected:raise ValueError('No failed generations to retry')
    directory.mkdir(parents=True,exist_ok=True)
    for name,records in [('inputs.jsonl',selected),('requests.jsonl',retry_requests.values())]:
        with (directory/name).open('w') as output:
            for row in records:output.write(json.dumps(row)+'\n')
    meta={**parent_meta,'queries':len(selected),'unique_model_requests':len(retry_requests),
        'prepared_utc':datetime.now(timezone.utc).isoformat(),'temperature':0.2,
        'parent_run':str(parent.resolve()),'parent_prepare_sha256':checksum(parent/'prepare.json'),
        'initial_failed_response_sha256':parent_hashes,
        'policy':'User-authorized second attempt for invalid generations only; same SQL-only prompt; no model feedback; temperature 0.2; one candidate per distinct failed input.',
        'retry_runner_sha256':checksum(Path(__file__))}
    for name in ('inputs.jsonl','requests.jsonl'):meta[name+'_sha256']=checksum(directory/name)
    save(directory/'prepare.json',meta)


def merge_results(initial_path,retry_path,output):
    csv.field_size_limit(2**31-1)
    with initial_path.open(newline='') as source:initial=list(csv.DictReader(source))
    with retry_path.open(newline='') as source:retries={int(r['query_index']):r for r in csv.DictReader(source)}
    indices=[int(r['query_index']) for r in initial]
    if len(set(indices))!=len(indices) or not set(retries)<=set(indices):raise ValueError('Result indices differ')
    merged=[]
    for row in initial:
        retry=retries.get(int(row['query_index']))
        if retry is not None and row['generation_status']=='generated':raise ValueError('Retry would replace a valid initial generation')
        merged.append({**(retry if retry is not None else row),
            'rewrite_attempt':2 if retry is not None else 1,
            'initial_request_key':row['request_key'],'initial_generation_status':row['generation_status'],
            'initial_rewritten_status':row['rewritten_status'],'initial_error':row['error']})
    output.parent.mkdir(parents=True,exist_ok=True);temporary=output.with_suffix('.csv.part')
    fields=list(dict.fromkeys(key for row in merged for key in row))
    with temporary.open('w',newline='') as target:
        writer=csv.DictWriter(target,fieldnames=fields);writer.writeheader();writer.writerows(merged)
    temporary.replace(output)
    save(output.with_suffix('.summary.json'),{'queries':len(merged),'retry_entries':len(retries),
        'outcomes':dict(Counter(r['rewritten_status'] for r in merged)),
        'generations':dict(Counter(r['generation_status'] for r in merged)),
        'initial_csv_sha256':checksum(initial_path),'retry_csv_sha256':checksum(retry_path),
        'csv_sha256':checksum(output),'updated_utc':datetime.now(timezone.utc).isoformat(),
        'equivalence_status':'not_checked','note':'Existing first-attempt benchmark measurements plus second-attempt outcomes for initial generation failures. Initial results retained unchanged.'})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--parent',type=Path,default=BASE/'results/ministral-14b-blind-pass1')
    parser.add_argument('--rewrite-run',type=Path,default=BASE/'results/ministral-14b-retry1')
    parser.add_argument('--work-dir',type=Path,default=BASE/'results/ministral-14b-retry1-benchmark')
    parser.add_argument('--initial-csv',type=Path,default=BASE/'ministral_14b_blind_pass1.csv')
    parser.add_argument('--initial-progress',type=Path,default=BASE/'ministral_14b_blind_pass1.summary.json')
    parser.add_argument('--output',type=Path,default=BASE/'ministral_14b_retry1.csv')
    parser.add_argument('--combined',type=Path,default=BASE/'ministral_14b_combined.csv')
    args=parser.parse_args();directory=args.rewrite_run.resolve();prepare_retry(args.parent,directory)
    stopping=threading.Event()
    signal.signal(signal.SIGINT,lambda *_:stopping.set());signal.signal(signal.SIGTERM,lambda *_:stopping.set())
    meta=json.loads((directory/'prepare.json').read_text())
    if checksum(args.parent/'prepare.json')!=meta['parent_prepare_sha256']:raise ValueError('Parent preparation changed')
    for key,expected in meta['initial_failed_response_sha256'].items():
        if checksum(args.parent/'responses'/(key+'.json'))!=expected:raise ValueError('Initial failure changed')
    inputs=read_jsonl(directory/'inputs.jsonl')
    requests={r['request_key']:r for r in read_jsonl(directory/'requests.jsonl')}
    by_request={}
    for row in inputs:
        row['input_sql']=requests[row['request_key']]['input_sql']
        by_request.setdefault(row['request_key'],[]).append(row)
    progress=directory/'retry-progress.json'
    def status(phase,**extra):
        record={'phase':phase,'queries':len(inputs),'updated_utc':datetime.now(timezone.utc).isoformat(),**extra}
        save(progress,record)
        receipt_path=args.output.with_suffix('.status.json')
        receipt=json.loads(receipt_path.read_text()) if receipt_path.exists() else {}
        save(receipt_path,{**receipt,**record,'status':phase,'runner_sha256':checksum(Path(__file__))})
    def store(request,response):
        if response['status']!='generated':return
        if response['input_sha256']!=request['input_sha256'] or digest(response['candidate_sql'])!=response['candidate_sha256']:
            raise ValueError('Retry candidate changed')
        sql_dir=directory/'sql';sql_dir.mkdir(exist_ok=True)
        for row in by_request[request['request_key']]:
            (sql_dir/f'{row["query_index"]:06d}.sql').write_text(response['candidate_sql'])
    from botocore.exceptions import ClientError,LoginRefreshRequired,NoCredentialsError
    try:
        status('generating')
        generate(directory,'mistral.ministral-3-14b-instruct','us-east-1',None,None,
            workers=4,on_saved=store,stop_event=stopping)
        if stopping.is_set():status('stopped');return 130
        # The original queue owns the only SQL worker until it explicitly finishes.
        while json.loads(args.initial_progress.read_text())['status']!='complete':
            status('waiting_for_initial_benchmark_queue')
            if stopping.wait(30):status('stopped');return 130
        status('benchmarking')
        runner=StreamingBenchmark(directory,args.work_dir.resolve(),BASE/'execution_profiled_fair.csv',
            args.output,inputs,300,3600,4,True)
        for request in requests.values():
            if stopping.is_set():runner.publish('stopped');status('stopped');return 130
            runner.accept(request,json.loads((directory/'responses'/(request['request_key']+'.json')).read_text()))
        merge_results(args.initial_csv,args.output,args.combined)
        runner.retries(stopping)
        runner.publish('stopped' if stopping.is_set() else 'complete')
        merge_results(args.initial_csv,args.output,args.combined)
        status('stopped' if stopping.is_set() else 'complete')
    except (ClientError,LoginRefreshRequired,NoCredentialsError) as error:
        status('blocked',error=str(error));print(str(error),file=sys.stderr);return 1
    return 0


if __name__=='__main__':sys.exit(main())
