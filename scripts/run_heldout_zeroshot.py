# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Maintain the frozen ID/OOD benchmark: one zero-shot Qwen candidate, timing, equality."""
import argparse
from collections import Counter
from datetime import datetime,timezone
import csv
import fcntl
import json
from pathlib import Path
import shutil
import subprocess
import sys

from benchmark_duckdb import BASE,ROOT,checksum,UNLIMITED_MEMORY
from blind_rewrite_pass import read_jsonl,digest
from qwen_local_rewrite_pass import local_request,MODEL,REVISION
from query_diagnostics import save
from benchmark_blind_rewrites import comparison,run_attempt
from execute_all_queries import FIELDS
from stream_blind_rewrites import StreamingBenchmark
from summarize_rewrite_timings import timing_row,summarize


def prepare(split,run,cache):
    split_meta=json.loads((split/'summary.json').read_text())
    for name,expected in split_meta['manifest_sha256'].items():
        if checksum(split/name)!=expected:raise ValueError('Frozen split changed: '+name)
    tests=read_jsonl(split/'test.jsonl');specs={r['query_index']:r for r in read_jsonl(split/'execution_tasks.jsonl')}
    if len(tests)!=1121 or any(r['split'] not in ('id_test','ood_test') for r in tests):raise ValueError('Not the frozen held-out population')
    if (run/'prepare.json').exists():
        meta=json.loads((run/'prepare.json').read_text())
        if meta['test_manifest_sha256']!=checksum(split/'test.jsonl'):raise ValueError('Held-out selection changed')
        return tests
    run.mkdir(parents=True,exist_ok=True);(run/'responses').mkdir(exist_ok=True)
    inputs=[];requests={};imported=[]
    for row in tests:
        index=row['query_index'];sql=row['sql']
        if digest(sql)!=row['input_sha256'] or checksum(BASE/row['source_path'])!=row['source_sha256']:
            raise ValueError('Test input changed')
        spec=dict(specs[index]);database=spec['database']
        if database!=':memory:':spec['database']=str(BASE/database)
        spec.update(sql=sql,source_sql=(BASE/row['source_path']).read_text(),
            executed_path=str(run/'original-inputs'/f'{index:06d}.sql'))
        request=local_request(sql,prefill_step_size=128);key=digest(json.dumps(request,sort_keys=True))
        inputs.append({'query_index':index,'dataset':row['dataset'],'query_id':row['query_id'],'role':'original',
            'split':row['split'],'request_key':key,'input_sha256':digest(sql),'task':spec,'compatibility_notes':[]})
        requests.setdefault(key,{'request_key':key,'input_sql':sql,'input_sha256':digest(sql),'request':request})
        old_key=digest(json.dumps(local_request(sql,prefill_step_size=512),sort_keys=True))
        old=cache/'responses'/(old_key+'.json')
        if old.exists() and not (run/'responses'/(key+'.json')).exists():
            response=json.loads(old.read_text())
            # Reuse first completed candidates, including invalid output; never select by score.
            # Infrastructure exceptions without a response are not completed LLM candidates.
            if response.get('response') and response['input_sha256']==digest(sql) and response['model_revision']==REVISION:
                response.update(request_key=key,cached_from_request_key=old_key,
                    cached_response_sha256=checksum(old),actual_prefill_step_size=512)
                save(run/'responses'/(key+'.json'),response);imported.append({'query_index':index,'source':str(old),'sha256':checksum(old)})
    for name,records in [('inputs.jsonl',inputs),('requests.jsonl',requests.values())]:
        with (run/name).open('w') as target:
            for record in records:target.write(json.dumps(record)+'\n')
    save(run/'prepare.json',{'queries':len(tests),'unique_model_requests':len(requests),
        'catalog_sha256':split_meta['source_catalog_sha256'],'test_manifest_sha256':checksum(split/'test.jsonl'),
        'model_id':MODEL,'model_revision':REVISION,'shot_count':0,'rewrite_attempt':1,
        'prefill_step_size':128,'cached_prefill_step_size':512,
        **{name+'_sha256':checksum(run/name) for name in ('inputs.jsonl','requests.jsonl')}})
    save(run/'cache_provenance.json',{'imports':imported,'policy':'First completed response reused regardless of parse/correctness/timing outcome; no model feedback. Model/runtime exceptions without output excluded.'})
    if (cache/'model_download.json').exists():shutil.copy2(cache/'model_download.json',run/'model_download.json')
    return tests


def write_csv(path,records):
    keys=list(dict.fromkeys(key for r in records for key in r));temporary=path.with_suffix('.csv.part')
    with temporary.open('w',newline='') as target:
        writer=csv.DictWriter(target,fieldnames=keys);writer.writeheader();writer.writerows(records)
    temporary.replace(path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split-dir',type=Path,default=BASE/'splits/v1')
    parser.add_argument('--work-dir',type=Path,default=BASE/'results/qwen-heldout-v1')
    parser.add_argument('--batch-size',type=int,default=16)
    parser.add_argument('--resume-prior-verifier',action='store_true')
    parser.add_argument('--prepare-only',action='store_true')
    parser.add_argument('--no-push',action='store_true')
    args=parser.parse_args();run=args.work_dir.resolve()
    if args.batch_size<1:parser.error('Batch size must be positive')
    tests=prepare(args.split_dir.resolve(),run,BASE/'results/qwen3_8-27b-pass1')
    if args.prepare_only:
        print('Prepared',len(tests),'held-out cases. Cached responses:',len(list((run/'responses').glob('*.json'))));return 0
    output=BASE/'qwen_heldout_v1.csv';raw=BASE/'qwen_heldout_v1_execution.csv'
    public=BASE/'qwen_heldout_v1.status.json';baseline_path=BASE/'qwen_heldout_v1_baseline.csv'
    def status(phase,**extra):
        save(public,{'status':phase,'queries':len(tests),'id_test':550,'ood_test':571,
            'model_id':MODEL,'shot_count':0,'rewrite_attempt':1,'test_manifest_sha256':checksum(args.split_dir/'test.jsonl'),
            'updated_utc':datetime.now(timezone.utc).isoformat(),**extra})
    with (run/'run.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Held-out benchmark already running')
        try:
            csv.field_size_limit(2**31-1)
            inputs=read_jsonl(run/'inputs.jsonl');requests={r['request_key']:r for r in read_jsonl(run/'requests.jsonl')}
            for row in inputs:row['input_sql']=requests[row['request_key']]['input_sql']
            with (BASE/'execution_profiled_fair.csv').open(newline='') as f:original={int(r['query_index']):r for r in csv.DictReader(f)}
            baseline_records=[];shared=run/'baseline/databases';shared.mkdir(parents=True,exist_ok=True)
            status('preparing_baselines')
            for row in inputs:
                index=row['query_index'];task=row['task'];checkpoint=run/'baseline/outcomes'/f'{index:06d}.json'
                old=original.get(index)
                if old and old['source_sha256']==task['source_sha256']:
                    record={**old,'baseline_origin':'carried_original_profiled_run'}
                elif checkpoint.exists():record=json.loads(checkpoint.read_text())
                else:
                    result,_=run_attempt(run/'baseline',shared,task,'baseline',300)
                    record={**{k:task.get(k,'') for k in FIELDS},**result,'query_index':index,
                        'timeout_seconds':300,'memory_limit':UNLIMITED_MEMORY,'baseline_origin':'new_supplemental_case'}
                    save(checkpoint,record)
                baseline_records.append(record)
            write_csv(baseline_path,baseline_records)
            runner=StreamingBenchmark(run,run/'benchmark',baseline_path,raw,inputs,300,3600,1)
            verdicts={};journal=run/'equivalence.jsonl'
            if journal.exists():verdicts={r['query_index']:r for r in read_jsonl(journal)}

            def publish(phase):
                records=[]
                for row in inputs:
                    index=row['query_index'];path=run/'responses'/(row['request_key']+'.json')
                    generation=json.loads(path.read_text()) if path.exists() else {'status':'pending','model_id':MODEL}
                    outcome=runner.observed.get(index,{'status':'pending'})
                    record=comparison(row,generation,runner.baseline.get(index,{}),outcome)
                    record.update(split=row['split'],shot_count=0,rewrite_attempt=1,
                        rewritten_sql_path=str(runner.sql_path(index)) if generation['status']=='generated' else '')
                    verdict=verdicts.get(index)
                    if verdict and verdict['benchmark_status']==outcome['status']:
                        record.update({k:v for k,v in verdict.items() if k.startswith('equivalence_')})
                    else:record.update(equivalence_status='not_verified',equivalence_reason='Benchmark or comparison pending',equivalence_scope='loaded_test_data')
                    records.append(record)
                write_csv(output,records)
                summary={'queries':len(records),'phase':phase,'test_manifest_sha256':checksum(args.split_dir/'test.jsonl'),
                    'outcomes':dict(Counter(r['rewritten_status'] for r in records)),
                    'equivalence_statuses':dict(Counter(r['equivalence_status'] for r in records)),
                    'csv_sha256':checksum(output),'updated_utc':datetime.now(timezone.utc).isoformat(),
                    'by_split':{name:summarize([timing_row(r) for r in records if r['split']==name]) for name in ('id_test','ood_test')}}
                save(output.with_suffix('.summary.json'),summary);status(phase,**{'outcomes':summary['outcomes'],'equivalence_statuses':summary['equivalence_statuses']})

            def benchmark_ready():
                ready=[]
                for request in requests.values():
                    path=run/'responses'/(request['request_key']+'.json')
                    if path.exists():runner.accept(request,json.loads(path.read_text()))
                for row in inputs:
                    index=row['query_index'];outcome=runner.observed.get(index)
                    if outcome and (index not in verdicts or verdicts[index]['benchmark_status']!=outcome['status']):
                        ready.append(runner.records[index])
                if ready:
                    key=digest(json.dumps([(r['query_index'],r['rewritten_status']) for r in ready]))
                    batch=run/'checks'/key;batch.mkdir(parents=True,exist_ok=True)
                    check_input=batch/'input.csv';write_csv(check_input,ready)
                    gate=batch/'ready.json';save(gate,{'phase':'complete'})
                    subprocess.run(['uv','run','scripts/verify_rewrite_results.py','--input',str(check_input),
                        '--wait-for',str(gate),'--work-dir',str(batch/'verification'),'--output',str(batch/'verdicts.csv'),
                        '--tasks-from',str(run/'inputs.jsonl'),'--baseline',str(baseline_path)],cwd=ROOT,check=True)
                    with (batch/'verdicts.csv').open(newline='') as source:
                        for verdict in csv.DictReader(source):
                            index=int(verdict['query_index']);record={**verdict,'query_index':index,'benchmark_status':runner.observed[index]['status']}
                            with journal.open('a') as target:target.write(json.dumps(record)+'\n')
                            verdicts[index]=record
                publish('running')

            benchmark_ready()
            while len(list((run/'responses').glob('*.json')))<len(requests):
                status('generating_next_batch',responses_saved=len(list((run/'responses').glob('*.json'))))
                generation=subprocess.run(['uv','run','--python','3.13','scripts/qwen_local_rewrite_pass.py','generate',
                    '--work-dir',str(run),'--limit',str(args.batch_size),'--public-status',str(public)],cwd=ROOT)
                # Child exit releases MLX weights before SQL timing or equality checks.
                benchmark_ready()
                if generation.returncode:raise RuntimeError('Model generation stopped on a runtime fault; completed candidates and benchmark rows are saved')
            runner.retries();benchmark_ready();runner.publish('complete');publish('complete')
            subprocess.run([sys.executable,'scripts/summarize_rewrite_timings.py','--input',str(output),
                '--output',str(BASE/'qwen_heldout_v1_timing_comparison.csv')],cwd=ROOT,check=True)
            if not args.no_push:
                artifacts=[f'benchmarks/{name}' for name in ('qwen_heldout_v1.csv','qwen_heldout_v1.summary.json',
                    'qwen_heldout_v1_execution.csv','qwen_heldout_v1_execution.summary.json','qwen_heldout_v1_baseline.csv',
                    'qwen_heldout_v1.status.json','qwen_heldout_v1_timing_comparison.csv','qwen_heldout_v1_timing_comparison.summary.json')]
                def git(*options):return subprocess.check_output(['git',*options],cwd=ROOT,text=True).strip()
                if git('branch','--show-current')!='main' or set(git('diff','--cached','--name-only').splitlines())-set(artifacts):
                    raise ValueError('Branch or staged files changed; final push needs review')
                subprocess.run(['git','add','--',*artifacts],cwd=ROOT,check=True)
                subprocess.run(['git','diff','--cached','--check'],cwd=ROOT,check=True)
                if git('diff','--cached','--name-only'):
                    subprocess.run(['git','commit','-m','Record frozen held-out zero-shot rewrite benchmark'],cwd=ROOT,check=True)
                subprocess.run(['git','push','origin','main'],cwd=ROOT,check=True)
        except Exception as error:
            status('needs_attention',error=str(error));raise
        finally:
            if args.resume_prior_verifier:
                log=(run/'resumed-ministral-verifier.log').open('a')
                subprocess.Popen(['uv','run','scripts/verify_rewrite_results.py','--upgrade-runner'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
                log.close()
    return 0


if __name__=='__main__':raise SystemExit(main())
