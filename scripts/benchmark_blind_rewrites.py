# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Benchmark frozen blind rewrites, without returning any observations to the model."""
import argparse
from collections import Counter
from datetime import datetime,timezone
import csv
import hashlib
import json
import multiprocessing as mp
import math
from pathlib import Path
import queue
import shutil
import time
import uuid

import duckdb
from benchmark_duckdb import ROOT,BASE,UNLIMITED_MEMORY,checksum
from execute_all_queries import child
from blind_rewrite_pass import read_jsonl,digest
from query_diagnostics import save,recover_diagnostics
from run_fair_benchmarks import FairQueue,stop

METRICS=['execution_ms','case_wall_ms','cpu_user_seconds','cpu_system_seconds',
         'cpu_utilization_percent','peak_rss_bytes','disk_read_bytes','disk_write_bytes',
         'duckdb_peak_buffer_memory_bytes','duckdb_peak_temp_dir_bytes','runtime_ms','setup_ms',
         'cpu_utilization_machine_percent','duckdb_cpu_time_seconds','duckdb_latency_seconds',
         'duckdb_bytes_read','duckdb_bytes_written']


def regression_limit_ms(baseline):
    if baseline.get('status')!='ok':return None
    try:value=float(baseline.get('execution_ms') or 0)
    except (ValueError,TypeError):return None
    return value*4 if value>0 and math.isfinite(value) else None


def comparison(input_row,generation,baseline,outcome):
    record={k:input_row[k] for k in ('query_index','dataset','query_id','role','request_key')}
    record.update(generation_status=generation.get('status','pending'),generation_ms=generation.get('generation_ms'),
                  model_id=generation.get('model_id'),rewritten_status=outcome['status'],
                  baseline_status=baseline.get('status'),equivalence_status='not_checked',optimization_verified=False,
                  error=outcome.get('error',''),diagnostics_path=outcome.get('diagnostics_path',''),
                  metrics_partial=outcome.get('metrics_partial'),input_sql=input_row['input_sql'],
                  rewritten_sql=generation.get('candidate_sql',''))
    record.update(regression_limit_ms=outcome.get('regression_limit_ms'),
                  regression_limit_factor=4,regression_limit_applied=outcome.get('regression_limit_ms') is not None)
    for key in METRICS:
        record['baseline_'+key]=baseline.get(key)
        record['rewritten_'+key]=outcome.get(key)
    if baseline.get('status')=='ok' and outcome['status']=='ok' and baseline.get('execution_ms') and outcome.get('execution_ms'):
        record['execution_ratio_baseline_over_rewrite']=float(baseline['execution_ms'])/outcome['execution_ms']
    return record


def run_attempt(directory,shared,task,stage,budget,heartbeat=None,execution_limit_ms=None):
    index=task['query_index'];context=mp.get_context('spawn')
    attempt_root=directory/'attempts'/f'{index:06d}-{stage}-{uuid.uuid4().hex[:8]}'
    scratch=attempt_root/'scratch';scratch.mkdir(parents=True)
    (attempt_root/'databases').symlink_to(shared,target_is_directory=True)
    settings=dict(threads=None,memory=UNLIMITED_MEMORY,spill='-1',profile=task.get('validation_original_sql') is None,scratch=scratch,
                  timeout=budget,setup_timeout=budget,case_timeout=budget)
    clock=context.Array('d',[0,0]) if execution_limit_ms is not None else None
    settings.update(execution_limit_ms=execution_limit_ms,execution_clock=clock)
    channel=context.Queue();process=context.Process(target=child,args=(channel,task,settings))
    start=time.monotonic();process.start();current={'query_index':index,'stage':stage,'pid':process.pid,'budget_seconds':budget}
    save(directory/'running.json',current);received=None
    while received is None:
        try:received=channel.get_nowait()
        except queue.Empty:pass
        if received is not None:break
        if clock is not None:
            with clock.get_lock():active,used=clock[:]
            elapsed=used+(time.monotonic()-active if active else 0)
            if elapsed*1000>execution_limit_ms:
                received={'status':'regression_limit','query_status':'regression_limit','phase':'worker',
                          'error':f'Rewrite exceeded 4x original execution limit ({execution_limit_ms:.6f} ms)'};break
        if time.monotonic()-start>=budget:
            received={'status':'timeout','query_status':'unknown','phase':'worker','error':f'{stage} deadline exceeded'};break
        if not process.is_alive():
            try:received=channel.get(timeout=.25)
            except queue.Empty:received={'status':'error','phase':'worker','error':f'Worker exit {process.exitcode}'}
            break
        if heartbeat is not None:heartbeat(current)
        time.sleep(min(.02,max(.0005,execution_limit_ms/10000)) if execution_limit_ms is not None else .02)
    if received.get('phase')!='worker':process.join(1)
    stop(process);channel.close()
    artifact=attempt_root/'queries'/f'{index:06d}';artifact.mkdir(parents=True,exist_ok=True)
    if received.get('phase')=='worker':received.update(recover_diagnostics(artifact))
    received.update(case_wall_ms=(time.monotonic()-start)*1000,diagnostics_path=str(artifact))
    if execution_limit_ms is not None:received['regression_limit_ms']=execution_limit_ms
    shutil.rmtree(scratch,ignore_errors=True)
    return received,artifact


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rewrite-run',type=Path,default=BASE/'results/ministral-14b-blind-pass1')
    parser.add_argument('--work-dir',type=Path,default=BASE/'results/ministral-14b-blind-pass1-benchmark')
    parser.add_argument('--baseline',type=Path,default=BASE/'execution_profiled_fair.csv')
    parser.add_argument('--output',type=Path,default=BASE/'ministral_14b_blind_pass1.csv')
    parser.add_argument('--slice-seconds',type=float,default=300)
    parser.add_argument('--retry-seconds',type=float,default=3600)
    parser.add_argument('--limit',type=int,help='Optional smoke test selecting the first N corpus entries')
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args()
    if min(args.slice_seconds,args.retry_seconds)<=0:parser.error('Time budgets must be positive')
    directory=args.work_dir.resolve();directory.mkdir(parents=True,exist_ok=True)
    prepared=json.loads((args.rewrite_run/'prepare.json').read_text())
    if prepared['catalog_sha256']!=checksum(BASE/'catalog.jsonl'):raise ValueError('Active catalog differs from the prepared inputs')
    for name in ('inputs.jsonl','requests.jsonl'):
        if checksum(args.rewrite_run/name)!=prepared[name+'_sha256']:raise ValueError(f'Prepared input changed: {name}')
    inputs=read_jsonl(args.rewrite_run/'inputs.jsonl');requests={r['request_key']:r for r in read_jsonl(args.rewrite_run/'requests.jsonl')}
    if args.limit is not None:
        if args.limit<1:parser.error('--limit must be positive')
        inputs=inputs[:args.limit]
    generations={};tasks={};observed={};response_hashes={}
    for row in inputs:
        index=row['query_index'];path=args.rewrite_run/'responses'/(row['request_key']+'.json')
        if not path.exists():raise ValueError(f'Generation is not finished for index {index}; generate all selected rewrites first')
        response=json.loads(path.read_text());response_hashes[row['request_key']]=checksum(path);generations[index]=response
        if response['input_sha256']!=row['input_sha256']:raise ValueError(f'Rewrite source differs: {index}')
        row['input_sql']=requests[row['request_key']]['input_sql']
        if response['status']!='generated':
            observed[index]={'status':'generation_error','error':response.get('error','Invalid model output')};continue
        if digest(response['candidate_sql'])!=response['candidate_sha256']:raise ValueError(f'Candidate checksum differs: {index}')
        candidate=directory/'candidates'/f'{index:06d}.sql';candidate.parent.mkdir(exist_ok=True)
        candidate.write_text(response['candidate_sql'])
        # A candidate path is absent from the compatibility map: no silent repair.
        tasks[index]={**row['task'],'sql':response['candidate_sql'],'executed_path':str(candidate)}
    csv.field_size_limit(2**31-1)
    with args.baseline.open(newline='') as source:baseline={int(r['query_index']):r for r in csv.DictReader(source)}
    metadata={'duckdb_version':duckdb.__version__,'queries':len(inputs),'catalog_sha256':prepared['catalog_sha256'],
              'inputs_sha256':checksum(args.rewrite_run/'inputs.jsonl'),'baseline_sha256':checksum(args.baseline),
              'responses_sha256':digest(json.dumps(response_hashes,sort_keys=True)),
              'runner_sha256':checksum(Path(__file__)),'worker_sha256':checksum(Path(__file__).with_name('execute_all_queries.py')),
              'diagnostics_sha256':checksum(Path(__file__).with_name('query_diagnostics.py')),
              'slice_seconds':args.slice_seconds,'retry_seconds':args.retry_seconds,
              'started_utc':datetime.now(timezone.utc).isoformat(),'equivalence_status':'not_checked',
              'note':'Frozen SQL-only model outputs; no model feedback. One sample, no warmup. Ratios are unverified latency comparisons, not proven semantic-preserving speedups.'}
    policy=FairQueue(list(tasks),[]);journal=directory/'attempts.jsonl';meta=directory/'run.json'
    if meta.exists():
        if not args.resume:raise ValueError('Benchmark exists; use --resume')
        old=json.loads(meta.read_text())
        for key in ('inputs_sha256','baseline_sha256','responses_sha256','runner_sha256','worker_sha256','diagnostics_sha256','slice_seconds','retry_seconds'):
            if old[key]!=metadata[key]:raise ValueError(f'Resume differs: {key}')
        metadata=old
        for attempt in read_jsonl(journal):
            if policy.pop()!=(attempt['stage'],attempt['query_index']):raise ValueError('Attempt order differs')
            observed[attempt['query_index']]=policy.finish(attempt['stage'],attempt['query_index'],attempt['result'])
    else:save(meta,metadata);journal.touch()
    shared=directory/'databases';shared.mkdir(exist_ok=True);current=None;last_export=0

    def publish(finished=False):
        records=[comparison(r,generations[r['query_index']],baseline.get(r['query_index'],{}),
                 observed.get(r['query_index'],{'status':'pending'})) for r in inputs]
        keys=list(dict.fromkeys(k for r in records for k in r));args.output.parent.mkdir(parents=True,exist_ok=True)
        temporary=args.output.with_suffix('.csv.part')
        with temporary.open('w',newline='') as out:
            writer=csv.DictWriter(out,fieldnames=keys);writer.writeheader();writer.writerows(records)
        temporary.replace(args.output)
        summary={'queries':len(inputs),'completed':sum(r['rewritten_status'] not in ('pending','deferred') for r in records),
                 'status':dict(Counter(r['rewritten_status'] for r in records)),'first_pass_pending':len(policy.first),
                 'retry_pending':len(policy.retry),'running':current,'complete':finished,'updated_utc':datetime.now(timezone.utc).isoformat(),
                 'csv_sha256':checksum(args.output),'equivalence_status':'not_checked'}
        save(args.output.with_suffix('.summary.json'),summary);save(directory/'progress.json',summary)
        if finished:save(directory/'completion.json',summary)
    publish()
    with journal.open('a') as output:
        while item:=policy.pop():
            stage,index=item;budget=args.slice_seconds if stage=='first' else args.retry_seconds
            received,artifact=run_attempt(directory,shared,tasks[index],stage,budget,
                                          execution_limit_ms=regression_limit_ms(baseline.get(index,{})))
            observed[index]=policy.finish(stage,index,received)
            attempt={'query_index':index,'stage':stage,'budget_seconds':budget,'result':received,
                     'queue_status':observed[index]['status'],'finished_utc':datetime.now(timezone.utc).isoformat()}
            output.write(json.dumps(attempt)+'\n');output.flush();save(artifact/'outcome.json',attempt)
            print(f'{index}: {observed[index]["status"]}',flush=True);current=None
    publish(finished=True)


if __name__=='__main__':main()
