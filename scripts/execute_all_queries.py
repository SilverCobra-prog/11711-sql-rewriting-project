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
from benchmark_duckdb import BASE, ROOT, DATABASES, checksum, ident, literal, resource_config, UNLIMITED_MEMORY, without_comments
from duckdb_compat import compatible_sql, MANIFEST
from query_diagnostics import Diagnostics, save, recover_diagnostics

FIXTURES=BASE/'duckdb/data/upstream'
FIELDS=['query_index','dataset','query_id','role','schema','source_path','executed_path',
        'source_sha256','executed_sha256','duckdb_version','database','setup_mode',
        'status','query_status','phase','runtime_ms','setup_ms','rows_returned',
        'statements','timeout_seconds','threads','memory_limit','setup_notes','error',
        'source_sql','executed_sql','compatibility_notes','case_wall_ms','execution_ms',
        'cpu_user_seconds','cpu_system_seconds','cpu_utilization_percent','cpu_utilization_machine_percent',
        'peak_rss_bytes','disk_read_bytes','disk_write_bytes','duckdb_peak_buffer_memory_bytes',
        'duckdb_peak_temp_dir_bytes','duckdb_cpu_time_seconds','duckdb_latency_seconds',
        'duckdb_bytes_read','duckdb_bytes_written','diagnostics_path','profiles_available','profiles_expected','metrics_partial']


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


def jobs(include_references=True,include_excluded=False):
    records=[json.loads(line) for line in (BASE/'catalog.jsonl').read_text().splitlines()]
    if include_excluded:
        records += [json.loads(line) for line in (BASE/'catalog.excluded.jsonl').read_text().splitlines()]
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
        if 'query_index' in row:task['query_index']=row['query_index']
        output.append(task)
        if include_references and row.get('reference_path'):
            reference=BASE/row['reference_path']
            output.append({**task,'role':'reference','source_path':row['reference_path'],
                           **({'query_index':row['reference_query_index']} if 'reference_query_index' in row else {}),
                           'executed_path':row['reference_path'],'source_sha256':checksum(reference),
                           'source_sql':reference.read_text(),'sql':reference.read_text()})
    for index,task in enumerate(output,1):task.setdefault('query_index',index)
    assert len({task['query_index'] for task in output})==len(output),'Duplicate query indices'
    return sorted(output,key=lambda t:t['query_index'])


def localized(sql,workspace,notes):
    # BENCHMARK_DIR is a per-case writable directory in the upstream runner.
    # Resolve it here, once the isolated workspace is known, for setup and query.
    sql=sql.replace('${BENCHMARK_DIR}',str(workspace).replace("'","''"))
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


def execute_phase(con,sql,timeout,setup_notes=None,diagnostics=None,phase_name='query',
                  execution_limit_ms=None,execution_clock=None):
    expired=threading.Event();regression=threading.Event();execution_seconds=0.0
    def interrupt():expired.set();con.interrupt()
    def interrupt_regression():regression.set();con.interrupt()
    def outcome():return 'regression_limit' if regression.is_set() else 'timeout' if expired.is_set() else 'ok'
    timer=None
    if timeout is not None:
        timer=threading.Timer(timeout,interrupt);timer.daemon=True;timer.start()
    start=time.perf_counter()
    try:
        count=0
        statements=con.extract_statements(sql)
        for statement in statements:
            # Upstream fixtures sometimes impose their own memory/thread caps.
            # Preserve source files, but let the requested run settings prevail.
            if setup_notes is not None and str(statement.type)=='StatementType.SET' and re.match(
                r'^\s*(?:SET|RESET)\s+(?:(?:GLOBAL|SESSION|LOCAL)\s+)?'
                r'(?:memory_limit|max_memory|threads|worker_threads|max_temp_directory_size)\b',
                without_comments(statement.query),re.I):
                setup_notes.add('Fixture resource overrides skipped; runner resource settings used')
                continue
            handle=None;statement_rows=0
            try:
                if expired.is_set():raise TimeoutError('Execution deadline exceeded')
                if diagnostics:handle=diagnostics.before(con,statement,phase_name)
                if expired.is_set():raise TimeoutError('Execution deadline exceeded during diagnostics')
                execution_timer=None
                if execution_limit_ms is not None:
                    remaining_execution=execution_limit_ms/1000-execution_seconds
                    if remaining_execution<=0:
                        regression.set();raise TimeoutError('4x original execution limit exceeded')
                statement_started=time.monotonic()
                if handle:handle[1]['execution_started']=True
                if execution_clock is not None:
                    with execution_clock.get_lock():execution_clock[:]=[statement_started,execution_seconds]
                try:
                    if execution_limit_ms is not None:
                        execution_timer=threading.Timer(remaining_execution,interrupt_regression)
                        execution_timer.daemon=True;execution_timer.start()
                    con.execute(statement)
                    while batch:=con.fetchmany(10000):
                        count+=len(batch);statement_rows+=len(batch)
                        if expired.is_set():raise TimeoutError('Execution deadline exceeded while fetching')
                        if regression.is_set():raise TimeoutError('4x original execution limit exceeded while fetching')
                finally:
                    execution_seconds+=time.monotonic()-statement_started
                    if execution_clock is not None:
                        with execution_clock.get_lock():execution_clock[:]=[0,execution_seconds]
                    if execution_timer is not None:execution_timer.cancel();execution_timer.join()
                    if execution_limit_ms is not None and execution_seconds*1000>execution_limit_ms:regression.set()
            except Exception as error:
                if handle:diagnostics.after(con,handle,outcome() if outcome()!='ok' else 'error',statement_rows,str(error))
                raise
            else:
                if handle:diagnostics.after(con,handle,outcome(),statement_rows)
        elapsed=(time.perf_counter()-start)*1000
        return {'status':outcome(),'runtime_ms':elapsed,
                'rows_returned':count,'statements':len(statements)}
    except Exception as error:
        return {'status':outcome() if outcome()!='ok' else 'error',
                'runtime_ms':(time.perf_counter()-start)*1000,'error':str(error)}
    finally:
        if timer is not None:timer.cancel();timer.join()


def child(channel,task,settings):
    con=None;workspace=None;diagnostics=None;case_started=time.monotonic()
    def remaining(budget):
        if settings.get('case_timeout') is not None:
            case_remaining=max(.001,settings['case_timeout']-(time.monotonic()-case_started))
            return min(budget,case_remaining) if budget is not None else case_remaining
        return budget
    result={'duckdb_version':duckdb.__version__,'setup_notes':'','setup_ms':0,
            'executed_sql':task['sql'],'executed_sha256':hashlib.sha256(task['sql'].encode()).hexdigest()}
    try:
        if settings.get('profile'):
            diagnostics=Diagnostics(Path(settings['scratch']).parent/'queries'/f'{task["query_index"]:06d}',task)
        query_sql,compatibility_notes=compatible_sql(task['sql'],task.get('executed_path',''))
        result.update(executed_sql=query_sql,executed_sha256=hashlib.sha256(query_sql.encode()).hexdigest(),
                      compatibility_notes='; '.join(compatibility_notes))
        workspace=Path(tempfile.mkdtemp(prefix=f'{task["query_index"]}-',dir=str(settings['scratch'])))
        if task['database']!=':memory:':
            if not Path(task['database']).is_file():raise FileNotFoundError(task['database'])
            con=duckdb.connect(task['database'],read_only=True,config={
                **resource_config(settings),
                'enable_external_access':'false','temp_directory':str(workspace/'spill')})
        else:
            os.chdir(workspace)
            (workspace/'duckdb_benchmark_data').mkdir()
            con=duckdb.connect(config={**resource_config(settings),'temp_directory':str(workspace/'spill')})
        con.execute('SET enable_progress_bar=false')
        if diagnostics:diagnostics.configure(con)
        result['threads']=con.execute("SELECT current_setting('threads')").fetchone()[0]
        setup_error=None;notes=set()
        if task['plan'] is not None:
            start=time.perf_counter();plan=task['plan']
            if plan.get('error'):setup_error=plan['error']
            else:
                for extension in plan['requires']:
                    if extension in ('parquet','json'):continue
                    if not re.fullmatch(r'\w+',extension):setup_error=f'Unsupported extension name: {extension}';break
                    setup_remaining=None if settings['setup_timeout'] is None else settings['setup_timeout']-(time.perf_counter()-start)
                    if setup_remaining is not None and setup_remaining<=0:setup_error='Fixture setup exceeded its deadline';break
                    phase=execute_phase(con,'LOAD '+extension,remaining(setup_remaining),diagnostics=diagnostics,phase_name='setup')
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
                        setup_remaining=None if settings['setup_timeout'] is None else settings['setup_timeout']-(time.perf_counter()-start)
                        if setup_remaining is not None and setup_remaining<=0:setup_error='Fixture setup exceeded its deadline';break
                        phase=execute_phase(con,sql,remaining(setup_remaining),setup_notes=notes,diagnostics=diagnostics,phase_name='setup')
                        if phase['status']!='ok':setup_error=phase.get('error',phase['status']);break
            result['setup_ms']=(time.perf_counter()-start)*1000
            result['executed_sql']=localized(query_sql,workspace,notes)
            result['executed_sha256']=hashlib.sha256(result['executed_sql'].encode()).hexdigest()
            result['setup_notes']='; '.join(sorted(notes))
        # Parse every query, even when its fixture setup failed. This distinguishes
        # source SQL compatibility from inability to prepare the underlying fixture.
        if diagnostics:
            diagnostics.context(con,task['database'])
            (diagnostics.path/'executed.sql').write_text(result['executed_sql'])
        statements=con.extract_statements(result['executed_sql'])
        if not statements or any(str(s.type) not in ('StatementType.SELECT','StatementType.EXPLAIN') for s in statements):
            result.update(status='error',query_status='not_read_only',phase='parse',error='Query contains a non-read-only statement')
        else:
            if task['plan'] is not None:
                allowed=[str(FIXTURES),str(BASE/'duckdb/data/external'),str(workspace)]
                if diagnostics:allowed.append(str(diagnostics.path))
                con.execute('SET allowed_directories=['+','.join(literal(p) for p in allowed)+']')
                con.execute('SET enable_external_access=false')
            if task.get('validation_original_sql') is not None:
                from result_equivalence import compare_results
                original_sql=task['validation_original_sql']
                if task['plan'] is not None:original_sql=localized(original_sql,workspace,notes)
                query_result=compare_results(con,original_sql,result['executed_sql'],workspace,
                    settings.get('execution_limit_ms'),settings.get('execution_clock'))
            else:
                query_result=execute_phase(con,result['executed_sql'],remaining(settings['timeout']),diagnostics=diagnostics,
                    execution_limit_ms=settings.get('execution_limit_ms'),execution_clock=settings.get('execution_clock'))
            result.update(query_result,query_status=query_result['status'],phase='query')
            if setup_error:
                result.update(status='error',phase='setup',error='SETUP: '+setup_error+'; QUERY: '+query_result.get('error',query_result['status']))
    except Exception as error:
        result.update(status='error',query_status='error',phase='parse_or_open',error=str(error))
    finally:
        if diagnostics:
            try:
                if con is not None:result.update(diagnostics.finish(con))
            except Exception as error:result['diagnostics_error']=str(error)
            result['diagnostics_path']=str(diagnostics.path)
        result['case_wall_ms']=(time.monotonic()-case_started)*1000
        if diagnostics:save(diagnostics.path/'outcome.json',result)
        channel.put(result)
        if con is not None:con.close()
        if workspace is not None:
            os.chdir(ROOT);shutil.rmtree(workspace,ignore_errors=True)


def export_run(tasks,completed,path,metadata,finished=False):
    """Publish all indexed rows, explicitly marking cases not finished yet."""
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.csv.part');counts=Counter();datasets={}
    with temporary.open('w',newline='',encoding='utf-8') as output:
        writer=csv.DictWriter(output,fieldnames=FIELDS,extrasaction='ignore');writer.writeheader()
        for task in tasks:
            row=completed.get(task['query_index'])
            if row is None:
                row={k:task.get(k,'') for k in FIELDS}
                row.update(status='pending',query_status='not_run',phase='pending',executed_sql='',executed_sha256='')
            writer.writerow(row);counts[row['status']]+=1
            datasets.setdefault(row['dataset'],Counter())[row['status']]+=1
    temporary.replace(path)
    summary={'queries':len(tasks),'completed':len(completed),'status':dict(counts),
             'by_dataset':{key:dict(value) for key,value in datasets.items()},
             'csv':str(path.relative_to(ROOT)),'csv_sha256':checksum(path)}
    save(path.with_suffix('.summary.json'),summary)
    public={**metadata,'complete':finished,'updated_utc':datetime.now(timezone.utc).isoformat(),
            'settings':{k:v for k,v in metadata['settings'].items() if k!='scratch'}}
    if finished:public['finished_utc']=public['updated_utc']
    save(path.with_suffix('.run.json'),public)
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workers',type=int,default=1)
    parser.add_argument('--threads',type=int,help='Engine threads; default: DuckDB automatic')
    parser.add_argument('--memory',default=UNLIMITED_MEMORY)
    parser.add_argument('--spill',default='-1',help='Temporary disk budget; default: unlimited')
    parser.add_argument('--timeout',type=float,help='Optional query deadline in seconds')
    parser.add_argument('--setup-timeout',type=float,help='Optional total fixture setup deadline in seconds')
    parser.add_argument('--case-timeout',type=float,help='Hard wall-clock limit including setup, diagnostics and execution')
    parser.add_argument('--profile',action='store_true',help='Save detailed DuckDB profiles, plans and OS resource time series')
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--limit',type=int)
    parser.add_argument('--datasets',nargs='+')
    parser.add_argument('--query-indices',type=Path,help='JSON array of stable query indices to retest')
    parser.add_argument('--output',default='benchmarks/execution_results.csv')
    parser.add_argument('--work-dir',default='benchmarks/results/all-query-execution')
    parser.add_argument('--no-references',action='store_true')
    args=parser.parse_args()
    if args.workers<=0 or any(v is not None and v<=0 for v in (args.threads,args.timeout,args.setup_timeout,args.case_timeout)):
        parser.error('Explicit resource limits and worker count must be positive')
    if args.limit is not None and args.limit<1:parser.error('--limit must be positive')
    tasks=jobs(not args.no_references)
    if args.datasets:tasks=[t for t in tasks if t['dataset'] in args.datasets]
    selection=None
    if args.query_indices:
        indices=json.loads(args.query_indices.read_text())
        if not isinstance(indices,list) or not indices or any(type(i) is not int or i<1 for i in indices):
            parser.error('--query-indices must contain a nonempty JSON array of positive integers')
        if len(indices)!=len(set(indices)):parser.error('--query-indices contains duplicates')
        unknown=set(indices)-{t['query_index'] for t in tasks}
        if unknown:parser.error(f'Unknown or excluded query indices: {sorted(unknown)}')
        tasks=[t for t in tasks if t['query_index'] in set(indices)]
        selection={'path':str(args.query_indices),'sha256':checksum(args.query_indices)}
    if args.limit:tasks=tasks[:args.limit]
    directory=ROOT/args.work_dir;directory.mkdir(parents=True,exist_ok=True)
    scratch=directory/'scratch';scratch.mkdir(exist_ok=True)
    settings={'threads':args.threads,'memory':args.memory,'spill':args.spill,'timeout':args.timeout,
              'setup_timeout':args.setup_timeout,'case_timeout':args.case_timeout,'profile':args.profile,'scratch':scratch}
    configuration={k:str(v) if isinstance(v,Path) else v for k,v in settings.items()}
    run_meta={'duckdb_version':duckdb.__version__,'python_version':platform.python_version(),
              'platform':platform.platform(),'catalog_sha256':checksum(BASE/'catalog.jsonl'),
              'runner_sha256':checksum(Path(__file__)),'settings':configuration,
              'compatibility_sha256':checksum(MANIFEST),
              'diagnostics_sha256':checksum(Path(__file__).with_name('query_diagnostics.py')),
              'selection':selection,
              'query_indices_sha256':hashlib.sha256(json.dumps([t['query_index'] for t in tasks]).encode()).hexdigest(),
              'queries':len(tasks),'workers':args.workers,'warmup':0,'repeats':1,
              'logical_cpu_count':os.cpu_count(),'telemetry_interval_seconds':.25 if args.profile else None,
              'note':'Concurrent execution-coverage sweep; runtimes are not warmed or isolated benchmark measurements.'}
    meta_path=directory/'run.json';checkpoint=directory/'checkpoint.jsonl'
    completed={}
    if args.resume and checkpoint.exists():
        old=json.loads(meta_path.read_text())
        for key in ('duckdb_version','catalog_sha256','runner_sha256','compatibility_sha256','diagnostics_sha256','query_indices_sha256','settings','queries'):
            if old[key]!=run_meta[key]:raise ValueError(f'Resume configuration differs: {key}')
        for line in checkpoint.read_text().splitlines():
            if line.strip():
                record=json.loads(line);completed[record['query_index']]=record
    elif checkpoint.exists():raise SystemExit('Run directory already contains results; use --resume or choose --work-dir')
    else:
        run_meta['started_utc']=datetime.now(timezone.utc).isoformat()
        meta_path.write_text(json.dumps(run_meta,indent=2)+'\n')
        if args.profile:
            provenance=directory/'provenance';provenance.mkdir(exist_ok=True)
            for name in ('execute_all_queries.py','benchmark_duckdb.py','duckdb_compat.py','query_diagnostics.py'):
                shutil.copy2(Path(__file__).with_name(name),provenance/name)
            for source in (BASE/'catalog.jsonl',MANIFEST,BASE/'execution_databases.json'):
                shutil.copy2(source,provenance/source.name)
            with (provenance/'tasks.jsonl').open('w') as output:
                for task in tasks:output.write(json.dumps(task)+'\n')
    pending=[task for task in tasks if task['query_index'] not in completed]
    output_path=ROOT/args.output;metadata=json.loads(meta_path.read_text())
    export_run(tasks,completed,output_path,metadata)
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
                deadline=None if args.timeout is None or args.setup_timeout is None else args.timeout+args.setup_timeout+15
                if args.case_timeout is not None:deadline=args.case_timeout
                if received is None and process.is_alive() and (deadline is None or time.monotonic()-started<deadline):continue
                if received is None:
                    if process.is_alive():received={'status':'timeout','query_status':'unknown','phase':'worker','error':'Case wall-clock deadline exceeded'}
                    else:
                        try:received=channel.get(timeout=.25)
                        except queue.Empty:received={'status':'error','query_status':'unknown','phase':'worker','error':f'Worker exited with code {process.exitcode}'}
                process.join(timeout=0 if received.get('phase')=='worker' else (1 if deadline is not None else None))
                if process.is_alive():
                    process.terminate();process.join(timeout=2)
                    if process.is_alive():process.kill();process.join()
                received['case_wall_ms']=(time.monotonic()-started)*1000
                if args.profile:
                    artifact=directory/'queries'/f'{index:06d}';artifact.mkdir(parents=True,exist_ok=True)
                    if received.get('phase')=='worker':received.update(recover_diagnostics(artifact))
                    received['diagnostics_path']=str(artifact)
                    save(artifact/'outcome.json',{**task,**received})
                channel.close()
                for leftover in scratch.glob(f'{index}-*'):
                    shutil.rmtree(leftover,ignore_errors=True)
                record={k:task.get(k,'') for k in FIELDS}
                record.update(executed_sql=task['sql'],executed_sha256=hashlib.sha256(task['sql'].encode()).hexdigest())
                record.update(received)
                record.update(duckdb_version=duckdb.__version__,timeout_seconds=args.timeout,
                              threads=received.get('threads',args.threads),memory_limit=args.memory)
                record['database']=task['database'].replace(str(ROOT)+'/','')
                record.setdefault('executed_sql',task['sql'])
                completed[index]=record;log.write(json.dumps(record)+'\n');log.flush()
                del running[index]
            if time.monotonic()-last_update>10:
                print(f'{len(completed)}/{len(tasks)} '+str(dict(Counter(r['status'] for r in completed.values()))),flush=True)
                export_run(tasks,completed,output_path,metadata)
                save(directory/'progress.json',{'completed':len(completed),'queries':len(tasks),
                     'running_indices':list(running),'updated_utc':datetime.now(timezone.utc).isoformat()})
                last_update=time.monotonic()
            time.sleep(.02)
    assert len(completed)==len(tasks),(len(completed),len(tasks))
    summary=export_run(tasks,completed,output_path,metadata,finished=True)
    save(directory/'progress.json',{'completed':len(completed),'queries':len(tasks),'running_indices':[],
                                  'complete':True,'updated_utc':datetime.now(timezone.utc).isoformat()})
    print(json.dumps(summary,indent=2),flush=True)


if __name__=='__main__':main()
