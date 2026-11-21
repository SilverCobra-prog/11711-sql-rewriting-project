# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3", "boto3>=1.40", "botocore[crt]>=1.40"]
# ///
"""Generate blind rewrites concurrently, feeding one profiled DuckDB worker."""
import argparse
from collections import Counter,defaultdict
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
import signal
import threading
import time

from benchmark_duckdb import BASE,checksum
from benchmark_blind_rewrites import comparison,run_attempt,regression_limit_ms
from blind_rewrite_pass import generate,read_jsonl,digest,export_candidates
from query_diagnostics import save


class StreamingBenchmark:
    def __init__(self,rewrite_run,directory,baseline_path,output,inputs,slice_seconds,retry_seconds,
                 generation_workers=1,allow_runner_upgrade=False):
        self.rewrite_run=rewrite_run;self.directory=directory;self.output=output
        self.inputs=inputs;self.slice_seconds=slice_seconds;self.retry_seconds=retry_seconds
        self.generation_workers=generation_workers
        self.by_request=defaultdict(list)
        for row in inputs:self.by_request[row['request_key']].append(row)
        self.shared=directory/'databases';self.shared.mkdir(parents=True,exist_ok=True)
        csv.field_size_limit(2**31-1)
        with baseline_path.open(newline='') as source:
            self.baseline={int(row['query_index']):row for row in csv.DictReader(source)}
        self.metadata={'inputs_sha256':checksum(rewrite_run/'inputs.jsonl'),
            'requests_sha256':checksum(rewrite_run/'requests.jsonl'),'baseline_sha256':checksum(baseline_path),
            'selected_indices':[r['query_index'] for r in inputs],
            'slice_seconds':slice_seconds,'retry_seconds':retry_seconds,
            'generation_workers':generation_workers,
            'regression_limit_factor':4,
            'runner_sha256':checksum(Path(__file__)),
            'worker_sha256':checksum(Path(__file__).with_name('execute_all_queries.py')),
            'benchmark_sha256':checksum(Path(__file__).with_name('benchmark_blind_rewrites.py')),
            'diagnostics_sha256':checksum(Path(__file__).with_name('query_diagnostics.py'))}
        meta=directory/'stream.json'
        if meta.exists():
            old=json.loads(meta.read_text())
            changed={k for k in set(old)|set(self.metadata) if old.get(k)!=self.metadata.get(k)}
            if changed:
                if not allow_runner_upgrade or not changed<={'runner_sha256','generation_workers','worker_sha256','benchmark_sha256','regression_limit_factor'}:
                    raise ValueError('Streaming resume configuration differs: '+', '.join(sorted(changed)))
                save(directory/'history'/f'stream-before-concurrency-{time.time_ns()}.json',old)
                save(meta,self.metadata)
        else:save(meta,self.metadata)
        self.observed={};self.generations={};self.records={};self.current=None;self.last_publish=0
        self.journal=directory/'stream-attempts.jsonl'
        if self.journal.exists():
            for attempt in read_jsonl(self.journal):
                index=attempt['query_index'];self.observed[index]=attempt['result']
                response=rewrite_run/'responses'/(attempt['request_key']+'.json')
                if checksum(response)!=attempt['response_sha256']:raise ValueError(f'Response changed: {index}')
                self.generations[index]=json.loads(response.read_text())
        # Rebuild on resume: an interruption between the journal and CSV cannot lose a row.
        output.parent.mkdir(parents=True,exist_ok=True)
        self.fields=list(comparison(
            dict(query_index=0,dataset='',query_id='',role='',request_key='',input_sql=''),
            {},{},{'status':'pending'}))+['execution_ratio_baseline_over_rewrite','rewritten_sql_path']
        temporary=output.with_suffix('.csv.part')
        with temporary.open('w',newline='') as target:
            writer=csv.DictWriter(target,fieldnames=self.fields);writer.writeheader()
            for row in inputs:
                index=row['query_index']
                if index in self.observed:
                    record=self.record(row,self.generations[index],self.observed[index])
                    self.records[index]=record;writer.writerow(record)
        temporary.replace(output)
        self.publish()

    def sql_path(self,index):return self.rewrite_run/'sql'/f'{index:06d}.sql'

    def record(self,row,generation,outcome):
        request=json.loads((self.rewrite_run/'responses'/(row['request_key']+'.json')).read_text())
        if request['input_sha256']!=row['input_sha256']:raise ValueError('Rewrite input changed')
        record=comparison(row,generation,self.baseline.get(row['query_index'],{}),outcome)
        record['rewritten_sql_path']=str(self.sql_path(row['query_index'])) if generation['status']=='generated' else ''
        return record

    def publish(self,status='running',error=None):
        counts=Counter(r['status'] for r in self.observed.values())
        summary={'status':status,'queries':len(self.inputs),'stored_queries':sum(
            self.sql_path(r['query_index']).exists() for r in self.inputs),
            'benchmarked':sum(r['status'] not in ('generation_error',) for r in self.observed.values()),
            'terminal':sum(r['status']!='deferred' for r in self.observed.values()),
            'outcomes':dict(counts),'pending':len(self.inputs)-len(self.observed),
            'running':self.current,'updated_utc':datetime.now(timezone.utc).isoformat(),
            'equivalence_status':'not_checked','error':error}
        summary['generation_workers']=self.generation_workers
        summary['benchmark_workers']=1
        summary['regression_limit_factor']=4
        save(self.directory/'progress.json',summary)
        save(self.output.with_suffix('.summary.json'),summary)

    def heartbeat(self,current):
        self.current=current
        if time.monotonic()-self.last_publish>10:
            self.publish();self.last_publish=time.monotonic()

    def store(self,request,generation):
        # Disjoint request keys have disjoint index paths; only generation threads call this.
        for row in self.by_request[request['request_key']]:
            index=row['query_index']
            if generation['input_sha256']!=row['input_sha256']:raise ValueError(f'Source changed: {index}')
            if generation['status']=='generated':
                if digest(generation['candidate_sql'])!=generation['candidate_sha256']:raise ValueError('Candidate changed')
                path=self.sql_path(index);path.parent.mkdir(exist_ok=True)
                # Preserve the candidate text exactly; never repair it after execution feedback.
                path.write_text(generation['candidate_sql'])

    def accept(self,request,generation):
        # Called only in the main thread, even while other requests generate ahead.
        self.store(request,generation)
        for row in self.by_request[request['request_key']]:
            index=row['query_index'];self.generations[index]=generation
            if index not in self.observed:self.execute(row,generation,'first')

    def execute(self,row,generation,stage):
        index=row['query_index'];budget=self.slice_seconds if stage=='first' else self.retry_seconds
        if generation['status']!='generated':
            result={'status':'generation_error','error':generation.get('error','Invalid model output')}
        else:
            task={**row['task'],'sql':generation['candidate_sql'],'executed_path':str(self.sql_path(index).resolve())}
            limit=regression_limit_ms(self.baseline.get(index,{}))
            result,_=run_attempt(self.directory,self.shared,task,stage,budget,self.heartbeat,
                                 execution_limit_ms=limit)
            if stage=='first' and result['status']=='timeout':result={**result,'status':'deferred'}
        attempt={'query_index':index,'request_key':row['request_key'],'stage':stage,'budget_seconds':budget,
            'response_sha256':checksum(self.rewrite_run/'responses'/(row['request_key']+'.json')),
            'finished_utc':datetime.now(timezone.utc).isoformat(),'result':result}
        with self.journal.open('a') as target:target.write(json.dumps(attempt)+'\n');target.flush()
        self.observed[index]=result;record=self.record(row,generation,result);self.records[index]=record
        # Retry updates replace the earlier deferred row; first attempts append and flush immediately.
        if stage=='retry':
            temporary=self.output.with_suffix('.csv.part')
            with temporary.open('w',newline='') as target:
                writer=csv.DictWriter(target,fieldnames=self.fields);writer.writeheader();writer.writerows(self.records.values())
            temporary.replace(self.output)
        else:
            with self.output.open('a',newline='') as target:
                csv.DictWriter(target,fieldnames=self.fields).writerow(record);target.flush()
        self.current=None;self.publish();print(f'{index}: {result["status"]}; SQL saved',flush=True)

    def retries(self,stop_event=None):
        for row in self.inputs:
            if stop_event is not None and stop_event.is_set():break
            index=row['query_index']
            if self.observed.get(index,{}).get('status')=='deferred':self.execute(row,self.generations[index],'retry')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rewrite-run',type=Path,default=BASE/'results/ministral-14b-blind-pass1')
    parser.add_argument('--work-dir',type=Path,default=BASE/'results/ministral-14b-blind-pass1-stream')
    parser.add_argument('--baseline',type=Path,default=BASE/'execution_profiled_fair.csv')
    parser.add_argument('--output',type=Path,default=BASE/'ministral_14b_blind_pass1.csv')
    parser.add_argument('--model-id',default='mistral.ministral-3-14b-instruct')
    parser.add_argument('--region',default='us-east-1');parser.add_argument('--profile')
    parser.add_argument('--limit',type=int,help='Select first N corpus entries; use separate work/output paths for smoke tests')
    parser.add_argument('--slice-seconds',type=float,default=300)
    parser.add_argument('--retry-seconds',type=float,default=3600)
    parser.add_argument('--generation-workers',type=int,default=4)
    parser.add_argument('--upgrade-runner',action='store_true',help='Archive old runner metadata when explicitly upgrading scheduling code')
    args=parser.parse_args()
    if min(args.slice_seconds,args.retry_seconds)<=0 or (args.limit is not None and args.limit<1):parser.error('Budgets and limit must be positive')
    if args.generation_workers<1:parser.error('Generation workers must be positive')
    prepared=json.loads((args.rewrite_run/'prepare.json').read_text())
    if prepared['catalog_sha256']!=checksum(BASE/'catalog.jsonl'):raise ValueError('Active catalog changed')
    requests={r['request_key']:r for r in read_jsonl(args.rewrite_run/'requests.jsonl')}
    inputs=read_jsonl(args.rewrite_run/'inputs.jsonl')
    if args.limit is not None:inputs=inputs[:args.limit]
    for row in inputs:row['input_sql']=requests[row['request_key']]['input_sql']
    runner=StreamingBenchmark(args.rewrite_run.resolve(),args.work_dir.resolve(),args.baseline,args.output,
        inputs,args.slice_seconds,args.retry_seconds,args.generation_workers,args.upgrade_runner)
    stopping=threading.Event()
    def request_stop(signum,frame):
        stopping.set();print('Stopping after current benchmark and in-flight responses are saved.',flush=True)
    signal.signal(signal.SIGINT,request_stop);signal.signal(signal.SIGTERM,request_stop)
    from botocore.exceptions import ClientError
    try:
        generate(args.rewrite_run,args.model_id,args.region,args.profile,None,
            on_response=runner.accept,request_keys=set(runner.by_request),workers=args.generation_workers,
            on_saved=runner.store,stop_event=stopping,allow_runner_upgrade=args.upgrade_runner)
        if stopping.is_set():runner.publish('stopped');return 130
        runner.retries(stopping);runner.publish('stopped' if stopping.is_set() else 'complete')
    except ClientError as error:
        runner.publish('blocked',str(error));print(str(error),file=sys.stderr);return 1
    finally:export_candidates(args.rewrite_run)
    return 0


if __name__=='__main__':sys.exit(main())
