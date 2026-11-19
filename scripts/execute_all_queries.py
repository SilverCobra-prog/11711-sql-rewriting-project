# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Execute every catalog case and Effi-SQL reference; write a resumable indexed CSV."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import platform
import queue
import re
import shutil
import tempfile
import threading
import time

import duckdb
from benchmark_duckdb import BASE, ROOT, DATABASES, checksum, ident, literal

FIXTURES=BASE/'duckdb/data/upstream'
FIELDS=['query_index','dataset','query_id','role','schema','source_path','executed_path',
        'source_sha256','executed_sha256','duckdb_version','database','setup_mode',
        'status','query_status','phase','runtime_ms','setup_ms','rows_returned',
        'statements','timeout_seconds','threads','memory_limit','setup_notes','error',
        'source_sql','executed_sql']


def expand(path,variables=None,seen=None):
    variables=dict(variables or {});seen=set(seen or ())
    if path in seen:raise ValueError(f'Circular benchmark include: {path}')
    seen.add(path)
    text=(FIXTURES/path).read_text()
    for key,value in re.findall(r'^argument\s+(\w+)\s+(\S+)\s*$',text,re.M):variables.setdefault(key,value)
    variables.update(dict(re.findall(r'^([A-Za-z_]\w*)=(.*)$',text,re.M)))
    template=re.search(r'^template\s+(\S+)\s*$',text,re.M)
    if template:return expand(template[1],variables,seen)
    for key,value in variables.items():text=text.replace('${'+key+'}',value)
    lines=[]
    for line in text.splitlines():
        match=re.fullmatch(r'include\s+(\S+)\s*',line)
        lines.append(expand(match[1],variables,seen) if match else line)
    return '\n'.join(lines)


def setup_for(row):
    text=expand(row['definition'])
    lines=text.splitlines();loads=[];requires=[];init=[]
    for index,line in enumerate(lines):
        if line.startswith('require '):requires.append(line.split()[1])
        if line=='load':
            block=[]
            for following in lines[index+1:]:
                if not following.strip():break
                block.append(following)
            if block:loads.append('\n'.join(block))
        elif line.startswith('load '):
            path=FIXTURES/line[5:].strip()
            loads.append(path.read_text())
        if line=='init':
            block=[]
            for following in lines[index+1:]:
                if not following.strip():break
                block.append(following)
            if block:init.append('\n'.join(block))
    return {'loads':loads+init,'requires':sorted(set(requires))}


def jobs(include_references=True):
    records=[json.loads(line) for line in (BASE/'catalog.jsonl').read_text().splitlines()]
    lock=json.loads((BASE/'sources.lock.json').read_text())
    sources={item['path']:item for item in lock['files']}
    output=[]
    for row in records:
        original=BASE/row['path'];executed=original
        database=None;mode='native_database';plan=None
        if row['dataset']=='dsb':
            executed=BASE/'dsb/queries/sf1-seed997'/(original.stem+'.sql')
            database=DATABASES['dsb'];mode='generated_dsb_sf1_seed997_uniform'
        elif row['dataset']=='duckdb':
            row={**row,'definition':sources[row['source_path']]['source_path']}
            if row['id'].split('/')[0] in ('imdb','imdb_plan_cost'):
                database=DATABASES['job'];mode='shared_job_database'
            else:
                mode='isolated_fixture_setup_tpch_tpcds_sf0.01'
                try:plan=setup_for(row)
                except Exception as error:plan={'error':str(error),'loads':[],'requires':[]}
        elif row['dataset'] in ('sqlstorm','effi_sql'):database=DATABASES.get(row['schema'])
        elif row['dataset']=='musicbrainz':database=DATABASES['musicbrainz_spring2026']
        else:database=DATABASES.get(row['dataset'])
        task={'dataset':row['dataset'],'query_id':row['id'],'schema':row['schema'],'role':'original',
              'source_path':row['path'],'executed_path':str(executed.relative_to(BASE)),
              'source_sha256':checksum(original),'source_sql':original.read_text(),
              'sql':executed.read_text(),'database':str(database) if database else ':memory:',
              'setup_mode':mode,'plan':plan}
        output.append(task)
        if include_references and row.get('reference_path'):
            reference=BASE/row['reference_path']
            output.append({**task,'role':'reference','source_path':row['reference_path'],
                           'executed_path':row['reference_path'],'source_sha256':checksum(reference),
                           'source_sql':reference.read_text(),'sql':reference.read_text()})
    for index,task in enumerate(output,1):task['query_index']=index
    return output


def localized(sql,workspace,notes):
    config=json.loads((BASE/'data_sources.json').read_text())
    for item in config['downloads']:
        path=BASE/item['path']
        if path.is_file():
            sql=sql.replace(item['url'],str(path).replace("'","''"))
            if item['url'].startswith('https:'):
                sql=sql.replace(item['url'].replace('https:','http:',1),str(path).replace("'","''"))
    click=BASE/'duckdb/data/external/clickbench/hits_0.parquet'
    if click.exists():
        pattern=r"\[format\('https://datasets\.clickhouse\.com/hits_compatible/athena_partitioned/hits_\{\}\.parquet', x\) for x in range\(0, 100\)\]"
        sql,n=re.subn(pattern,lambda _:literal(click),sql)
        if n:notes.add('ClickBench uses only original partition 0')
    sql=sql.replace('benchmark/taxi/data/trips_*.csv.gz',str(BASE/'duckdb/data/external/taxi/trips_*.csv.gz'))
    def path_match(match):
        value=match[1]
        if not value.startswith(('data/','benchmark/','duckdb_benchmark_data/','/tmp/')):return match[0]
        before=sql[:match.start()].rstrip()
        is_output=bool(re.search(r'\bTO$',before,re.I))
        possible=FIXTURES/value
        if not is_output and (possible.exists() or ('*' in value and list(FIXTURES.glob(value)))):
            return literal(possible)
        target=workspace/value.lstrip('/')
        target.parent.mkdir(parents=True,exist_ok=True)
        return literal(target)
    sql=re.sub(r"'((?:[^']|'')*)'",path_match,sql)
    return sql


def execute_phase(con,sql,timeout):
    expired=threading.Event()
    def interrupt():expired.set();con.interrupt()
    timer=threading.Timer(timeout,interrupt);timer.daemon=True;timer.start()
    start=time.perf_counter()
    try:
        count=0
        statements=con.extract_statements(sql)
        for statement in statements:
            con.execute(statement)
            while batch:=con.fetchmany(10000):count+=len(batch)
        elapsed=(time.perf_counter()-start)*1000
        return {'status':'timeout' if expired.is_set() else 'ok','runtime_ms':elapsed,
                'rows_returned':count,'statements':len(statements)}
    except Exception as error:
        return {'status':'timeout' if expired.is_set() else 'error',
                'runtime_ms':(time.perf_counter()-start)*1000,'error':str(error)}
    finally:timer.cancel();timer.join()


def child(channel,task,settings):
    con=None;workspace=None
    result={'duckdb_version':duckdb.__version__,'setup_notes':'','setup_ms':0,
            'executed_sql':task['sql'],'executed_sha256':hashlib.sha256(task['sql'].encode()).hexdigest()}
    try:
        workspace=Path(tempfile.mkdtemp(prefix=f'{task["query_index"]}-',dir=str(settings['scratch'])))
        if task['database']!=':memory:':
            if not Path(task['database']).is_file():raise FileNotFoundError(task['database'])
            con=duckdb.connect(task['database'],read_only=True,config={
                'threads':str(settings['threads']),'memory_limit':settings['memory'],
                'enable_external_access':'false','temp_directory':str(workspace/'spill'),
                'max_temp_directory_size':'1GB'})
        else:
            os.chdir(workspace)
            (workspace/'duckdb_benchmark_data').mkdir()
            con=duckdb.connect(config={'threads':str(settings['threads']),
                'memory_limit':settings['memory'],'temp_directory':str(workspace/'spill'),
                'max_temp_directory_size':'1GB'})
        con.execute('SET enable_progress_bar=false')
        setup_error=None;notes=set()
        if task['plan'] is not None:
            start=time.perf_counter();plan=task['plan']
            if plan.get('error'):setup_error=plan['error']
            else:
                for extension in plan['requires']:
                    if extension in ('parquet','json'):continue
                    if not re.fullmatch(r'\w+',extension):setup_error=f'Unsupported extension name: {extension}';break
                    remaining=settings['setup_timeout']-(time.perf_counter()-start)
                    if remaining<=0:setup_error='Fixture setup exceeded its deadline';break
                    phase=execute_phase(con,'LOAD '+extension,remaining)
                    if phase['status']!='ok':setup_error=phase.get('error',phase['status']);break
                if not setup_error:
                    for sql in plan['loads']:
                        sql=localized(sql,workspace,notes)
                        sql,n=re.subn(r'(\bCALL\s+(?:dbgen|dsdgen)\s*\(\s*sf\s*=\s*)[^,)]+',
                                      r'\g<1>0.01',sql,flags=re.I)
                        if n:notes.add('TPC-H/TPC-DS setup scale forced to 0.01')
                        # All needed remote files must come from the local downloads.
                        if re.search(r"(?:read_\w+\s*\(\s*|ATTACH\s*)'https?://",sql,re.I):
                            setup_error='Setup still references a remote fixture without a local mapping';break
                        remaining=settings['setup_timeout']-(time.perf_counter()-start)
                        if remaining<=0:setup_error='Fixture setup exceeded its deadline';break
                        phase=execute_phase(con,sql,remaining)
                        if phase['status']!='ok':setup_error=phase.get('error',phase['status']);break
            result['setup_ms']=(time.perf_counter()-start)*1000
            result['executed_sql']=localized(task['sql'],workspace,notes)
            result['executed_sha256']=hashlib.sha256(result['executed_sql'].encode()).hexdigest()
            result['setup_notes']='; '.join(sorted(notes))
        # Parse every query, even when its fixture setup failed. This distinguishes
        # source SQL compatibility from inability to prepare the underlying fixture.
        statements=con.extract_statements(result['executed_sql'])
        if not statements or any(str(s.type) not in ('StatementType.SELECT','StatementType.EXPLAIN') for s in statements):
            result.update(status='error',query_status='not_read_only',phase='parse',error='Query contains a non-read-only statement')
        else:
            if task['plan'] is not None:
                allowed=[str(FIXTURES),str(BASE/'duckdb/data/external'),str(workspace)]
                con.execute('SET allowed_directories=['+','.join(literal(p) for p in allowed)+']')
                con.execute('SET enable_external_access=false')
            query_result=execute_phase(con,result['executed_sql'],settings['timeout'])
            result.update(query_result,query_status=query_result['status'],phase='query')
            if setup_error:
                result.update(status='error',phase='setup',error='SETUP: '+setup_error+'; QUERY: '+query_result.get('error',query_result['status']))
        channel.put(result)
    except Exception as error:
        result.update(status='error',query_status='error',phase='parse_or_open',error=str(error));channel.put(result)
    finally:
        if con is not None:con.close()
        if workspace is not None:
            os.chdir(ROOT);shutil.rmtree(workspace,ignore_errors=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--threads',type=int,default=1)
    parser.add_argument('--memory',default='1GB')
    parser.add_argument('--timeout',type=float,default=5)
    parser.add_argument('--setup-timeout',type=float,default=5)
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--limit',type=int)
    parser.add_argument('--datasets',nargs='+')
    parser.add_argument('--output',default='benchmarks/execution_results.csv')
    parser.add_argument('--work-dir',default='benchmarks/results/all-query-execution')
    parser.add_argument('--no-references',action='store_true')
    args=parser.parse_args()
    if min(args.workers,args.threads,args.timeout,args.setup_timeout)<=0:parser.error('Limits must be positive')
    tasks=jobs(not args.no_references)
    if args.datasets:tasks=[t for t in tasks if t['dataset'] in args.datasets]
    if args.limit:tasks=tasks[:args.limit]
    directory=ROOT/args.work_dir;directory.mkdir(parents=True,exist_ok=True)
    scratch=directory/'scratch';scratch.mkdir(exist_ok=True)
    settings={'threads':args.threads,'memory':args.memory,'timeout':args.timeout,
              'setup_timeout':args.setup_timeout,'scratch':scratch}
    configuration={k:str(v) if isinstance(v,Path) else v for k,v in settings.items()}
    run_meta={'duckdb_version':duckdb.__version__,'python_version':platform.python_version(),
              'platform':platform.platform(),'catalog_sha256':checksum(BASE/'catalog.jsonl'),
              'runner_sha256':checksum(Path(__file__)),'settings':configuration,
              'queries':len(tasks),'workers':args.workers,'warmup':0,'repeats':1,
              'note':'Concurrent execution-coverage sweep; runtimes are not warmed or isolated benchmark measurements.'}
    meta_path=directory/'run.json';checkpoint=directory/'checkpoint.jsonl'
    completed={}
    if args.resume and checkpoint.exists():
        old=json.loads(meta_path.read_text())
        for key in ('duckdb_version','catalog_sha256','runner_sha256','settings','queries'):
            if old[key]!=run_meta[key]:raise ValueError(f'Resume configuration differs: {key}')
        for line in checkpoint.read_text().splitlines():
            if line.strip():
                record=json.loads(line);completed[record['query_index']]=record
    elif checkpoint.exists():raise SystemExit('Run directory already contains results; use --resume or choose --work-dir')
    else:
        run_meta['started_utc']=datetime.now(timezone.utc).isoformat()
        meta_path.write_text(json.dumps(run_meta,indent=2)+'\n')
    pending=[task for task in tasks if task['query_index'] not in completed]
    context=mp.get_context('spawn');running={};position=0;last_update=time.monotonic()
    print(f'Executing {len(tasks)} indexed queries ({len(completed)} already completed), {args.workers} workers',flush=True)
    with checkpoint.open('a') as log:
        while position<len(pending) or running:
            while position<len(pending) and len(running)<args.workers:
                task=pending[position];position+=1
                channel=context.Queue();process=context.Process(target=child,args=(channel,task,settings))
                process.start();running[task['query_index']]=(task,process,channel,time.monotonic())
            for index,(task,process,channel,started) in list(running.items()):
                received=None
                try:received=channel.get_nowait()
                except queue.Empty:pass
                deadline=args.timeout+args.setup_timeout+15
                if received is None and process.is_alive() and time.monotonic()-started<deadline:continue
                if received is None:
                    if process.is_alive():received={'status':'timeout','query_status':'unknown','phase':'worker','error':'Outer deadline exceeded'}
                    else:
                        try:received=channel.get(timeout=.25)
                        except queue.Empty:received={'status':'error','query_status':'unknown','phase':'worker','error':f'Worker exited with code {process.exitcode}'}
                process.join(timeout=1)
                if process.is_alive():process.terminate();process.join()
                channel.close()
                for leftover in scratch.glob(f'{index}-*'):
                    shutil.rmtree(leftover,ignore_errors=True)
                record={k:task.get(k,'') for k in FIELDS}
                record.update(executed_sql=task['sql'],executed_sha256=hashlib.sha256(task['sql'].encode()).hexdigest())
                record.update(received)
                record.update(duckdb_version=duckdb.__version__,timeout_seconds=args.timeout,
                              threads=args.threads,memory_limit=args.memory)
                record['database']=task['database'].replace(str(ROOT)+'/','')
                record.setdefault('executed_sql',task['sql'])
                completed[index]=record;log.write(json.dumps(record)+'\n');log.flush()
                del running[index]
            if time.monotonic()-last_update>10:
                print(f'{len(completed)}/{len(tasks)} '+str(dict(Counter(r['status'] for r in completed.values()))),flush=True)
                last_update=time.monotonic()
            time.sleep(.02)
    assert len(completed)==len(tasks),(len(completed),len(tasks))
    path=ROOT/args.output;path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.csv.part')
    with temporary.open('w',newline='',encoding='utf-8') as output:
        writer=csv.DictWriter(output,fieldnames=FIELDS,extrasaction='ignore');writer.writeheader()
        for index in sorted(completed):writer.writerow(completed[index])
    temporary.replace(path)
    summary={'queries':len(tasks),'status':dict(Counter(r['status'] for r in completed.values())),
             'by_dataset':{name:dict(Counter(r['status'] for r in completed.values() if r['dataset']==name))
                           for name in sorted({r['dataset'] for r in completed.values()})},
             'csv':str(path.relative_to(ROOT)),'csv_sha256':checksum(path)}
    (path.with_suffix('.summary.json')).write_text(json.dumps(summary,indent=2)+'\n')
    public_meta={**json.loads(meta_path.read_text()),'finished_utc':datetime.now(timezone.utc).isoformat()}
    public_meta['settings'].pop('scratch',None)
    path.with_suffix('.run.json').write_text(json.dumps(public_meta,indent=2)+'\n')
    print(json.dumps(summary,indent=2),flush=True)


if __name__=='__main__':main()
