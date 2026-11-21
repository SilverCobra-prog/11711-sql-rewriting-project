# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Run untouched cases with short slices, then retry deferred cases once at the end."""
import argparse
from collections import Counter, deque
from datetime import datetime, timezone, timedelta
import hashlib
import json
import multiprocessing as mp
from pathlib import Path
import queue
import shutil
import time
import uuid

import duckdb
from execute_all_queries import ROOT, BASE, FIELDS, jobs, child, export_run, checksum
from query_diagnostics import save, recover_diagnostics


class FairQueue:
    def __init__(self,first,retry):
        self.first=deque(first);self.retry=deque(retry)

    def pop(self):
        if self.first:return 'first',self.first.popleft()
        if self.retry:return 'retry',self.retry.popleft()
        return None

    def finish(self,stage,index,result):
        if stage=='first' and result['status']=='timeout':
            self.retry.append(index)
            return {**result,'status':'deferred','query_status':result.get('query_status','timeout')}
        return result


def read_records(path):
    text=Path(path).read_text();lines=text.splitlines();result=[]
    for position,line in enumerate(lines):
        if not line.strip():continue
        try:result.append(json.loads(line))
        except ValueError:
            if position==len(lines)-1 and not text.endswith('\n'):break
            raise
    return result


def stop(process):
    if process.is_alive():
        process.terminate();process.join(timeout=2)
        if process.is_alive():process.kill();process.join()
    else:process.join()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous-run',type=Path,required=True)
    parser.add_argument('--work-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--slice-seconds',type=float,default=300)
    parser.add_argument('--retry-seconds',type=float,default=3600)
    parser.add_argument('--defer-index',type=int,nargs='*',default=[])
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args()
    if min(args.slice_seconds,args.retry_seconds)<=0:parser.error('Time budgets must be positive')
    previous=args.previous_run.resolve();directory=args.work_dir.resolve();output=args.output.resolve()
    directory.mkdir(parents=True,exist_ok=True)
    tasks=jobs();by_index={t['query_index']:t for t in tasks}
    old_metadata=json.loads((previous/'run.json').read_text())
    if old_metadata['duckdb_version']!=duckdb.__version__:raise ValueError('Engine version differs from carried results')
    if old_metadata['catalog_sha256']!=checksum(BASE/'catalog.jsonl'):raise ValueError('Active catalog changed')
    if old_metadata['diagnostics_sha256']!=checksum(Path(__file__).with_name('query_diagnostics.py')):
        raise ValueError('Profiler changed; carried measurements require explicit review')
    old={r['query_index']:r for r in read_records(previous/'checkpoint.jsonl')}
    for index,row in old.items():
        if index not in by_index:raise ValueError(f'Inactive carried index: {index}')
        for key in ('source_sha256','dataset','query_id','role'):
            if row[key]!=by_index[index][key]:raise ValueError(f'Carried query differs: {index} {key}')
    known_slow=[i for i,r in old.items() if r['status']=='timeout']
    for index in args.defer_index:
        if index not in by_index:parser.error(f'Unknown deferred index: {index}')
        if index not in known_slow:known_slow.append(index)
    first=[t['query_index'] for t in tasks if t['query_index'] not in old and t['query_index'] not in known_slow]
    policy=FairQueue(first,known_slow)
    observed={i:r for i,r in old.items() if i not in known_slow}
    for index in known_slow:
        record=old.get(index,{k:by_index[index].get(k,'') for k in FIELDS})
        observed[index]={**record,'status':'deferred','phase':'queue',
                         'error':'Queued for the retry pass; prior diagnostics are preserved.'}
    settings={k:old_metadata['settings'][k] for k in ('threads','memory','spill','profile')}
    configuration={'slice_seconds':args.slice_seconds,'retry_seconds':args.retry_seconds,
                   'defer_indices':args.defer_index,'resource_settings':settings}
    metadata={'duckdb_version':duckdb.__version__,'queries':len(tasks),'workers':1,
              'warmup':0,'repeats':1,'settings':configuration,'started_utc':datetime.now(timezone.utc).isoformat(),
              'runner_sha256':checksum(Path(__file__)),'worker_sha256':checksum(Path(__file__).with_name('execute_all_queries.py')),
              'diagnostics_sha256':old_metadata['diagnostics_sha256'],'catalog_sha256':old_metadata['catalog_sha256'],
              'previous_run':str(previous),'previous_run_metadata':old_metadata,
              'previous_checkpoint_sha256':checksum(previous/'checkpoint.jsonl'),
              'note':'One worker. Untouched cases first with a five-minute slice; timed-out cases move to the tail and get one bounded retry. Carried outcomes retain their original settings and paths.'}
    attempts_path=directory/'attempts.jsonl';meta_path=directory/'run.json';attempt_numbers=Counter()
    if meta_path.exists():
        if not args.resume:raise SystemExit('Run exists; use --resume')
        stored=json.loads(meta_path.read_text())
        for key in ('settings','runner_sha256','worker_sha256','diagnostics_sha256','catalog_sha256','previous_checkpoint_sha256'):
            if stored[key]!=metadata[key]:raise ValueError(f'Resume configuration differs: {key}')
        metadata=stored
        for attempt in read_records(attempts_path):
            item=policy.pop()
            if item!=(attempt['stage'],attempt['query_index']):raise ValueError('Attempt order differs from saved queue')
            index=attempt['query_index'];observed[index]=policy.finish(attempt['stage'],index,attempt['result'])
            attempt_numbers[index]+=1
    else:
        save(meta_path,metadata);attempts_path.touch()
        provenance=directory/'provenance';provenance.mkdir()
        for name in ('run_fair_benchmarks.py','execute_all_queries.py','benchmark_duckdb.py','duckdb_compat.py','query_diagnostics.py'):
            shutil.copy2(Path(__file__).with_name(name),provenance/name)
        shutil.copy2(BASE/'catalog.jsonl',provenance/'catalog.jsonl')
        save(provenance/'carried_results.json',old)
    shared=directory/'databases'
    if not shared.exists():shared.symlink_to(previous/'databases',target_is_directory=True)
    current=None;last_publish=0

    def publish(finished=False):
        summary=export_run(tasks,observed,output,metadata,finished=finished)
        summary['attempted']=len(observed)
        summary['completed']=sum(r['status'] not in ('deferred','pending') for r in observed.values())
        summary['first_pass_pending']=len(policy.first)
        summary['retry_pending']=len(policy.retry)
        save(output.with_suffix('.summary.json'),summary)
        state={**summary,'running':current,'updated_utc':datetime.now(timezone.utc).isoformat()}
        save(directory/'progress.json',state)
        return summary

    context=mp.get_context('spawn');publish()
    print(f'{len(observed)} carried/queued entries; {len(policy.first)} untouched; {len(policy.retry)} deferred',flush=True)
    with attempts_path.open('a') as log:
        while item:=policy.pop():
            stage,index=item;task=by_index[index];budget=args.slice_seconds if stage=='first' else args.retry_seconds
            attempt_numbers[index]+=1;number=attempt_numbers[index]
            attempt_root=directory/'attempts'/f'{index:06d}-{number:02d}-{stage}-{uuid.uuid4().hex[:8]}'
            scratch=attempt_root/'scratch';scratch.mkdir(parents=True)
            (attempt_root/'databases').symlink_to(shared,target_is_directory=True)
            case_settings={**settings,'timeout':budget,'setup_timeout':budget,'case_timeout':budget,'scratch':scratch}
            channel=context.Queue();process=context.Process(target=child,args=(channel,task,case_settings))
            started=time.monotonic();process.start()
            current={'query_index':index,'query_id':task['query_id'],'stage':stage,'attempt':number,
                     'pid':process.pid,'budget_seconds':budget,'started_utc':datetime.now(timezone.utc).isoformat(),
                     'deadline_utc':(datetime.now(timezone.utc)+timedelta(seconds=budget)).isoformat(),
                     'diagnostics_path':str(attempt_root/'queries'/f'{index:06d}')}
            save(attempt_root/'attempt.json',current);publish();received=None
            while received is None:
                try:received=channel.get_nowait()
                except queue.Empty:pass
                elapsed=time.monotonic()-started
                if received is not None:break
                if elapsed>=budget:
                    received={'status':'timeout','query_status':'unknown','phase':'worker',
                              'error':f'{stage} pass exceeded {budget:g} seconds'}
                    break
                if not process.is_alive():
                    try:received=channel.get(timeout=.25)
                    except queue.Empty:received={'status':'error','query_status':'unknown','phase':'worker',
                                               'error':f'Worker exited with code {process.exitcode}'}
                    break
                if time.monotonic()-last_publish>=10:publish();last_publish=time.monotonic()
                time.sleep(.02)
            if received.get('phase')!='worker':process.join(timeout=1)
            stop(process);channel.close()
            artifact=attempt_root/'queries'/f'{index:06d}';artifact.mkdir(parents=True,exist_ok=True)
            if received.get('phase')=='worker':received.update(recover_diagnostics(artifact))
            received['case_wall_ms']=(time.monotonic()-started)*1000
            record={k:task.get(k,'') for k in FIELDS}
            record.update(executed_sql=task['sql'],executed_sha256=hashlib.sha256(task['sql'].encode()).hexdigest())
            record.update(received,diagnostics_path=str(artifact),timeout_seconds=budget,
                          threads=received.get('threads',settings['threads']),memory_limit=settings['memory'])
            record['database']=task['database'].replace(str(ROOT)+'/','')
            observed[index]=policy.finish(stage,index,record)
            attempt={**current,'finished_utc':datetime.now(timezone.utc).isoformat(),'result':record,
                     'queue_status':observed[index]['status']}
            log.write(json.dumps(attempt)+'\n');log.flush()
            save(artifact/'outcome.json',attempt)
            save(artifact/'state.json',{'query_index':index,'stage':stage,'status':observed[index]['status'],
                                      'finished_utc':attempt['finished_utc']})
            shutil.rmtree(scratch,ignore_errors=True)
            print(f'{index} {stage}: {observed[index]["status"]}; untouched={len(policy.first)}, retry={len(policy.retry)}',flush=True)
            current=None;publish()
    summary=publish(finished=True)
    print(json.dumps(summary,indent=2),flush=True)


if __name__=='__main__':main()
