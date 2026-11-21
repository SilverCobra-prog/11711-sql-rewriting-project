# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Prepare native databases and benchmark SQL with recorded compatibility edits."""
import argparse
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
import statistics
import subprocess
import sys
import threading
import time

import duckdb
from duckdb_compat import compatible_sql, MANIFEST

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT/'benchmarks'
# DuckDB 1.4.3 resets memory_limit=-1 to 80% of RAM. Use a practically
# unbounded positive value instead; physical RAM and disk still apply.
UNLIMITED_MEMORY = '1000000TB'


def resource_config(settings):
    config={'memory_limit':settings['memory'], 'max_temp_directory_size':settings['spill']}
    if settings['threads'] is not None:config['threads']=str(settings['threads'])
    return config

DATABASES = {
    'tpch': BASE/'tpch/data/tpch-sf0.01.duckdb',
    'tpcds': BASE/'tpcds/data/tpcds-sf0.01.duckdb',
    'job': BASE/'job/data/job.duckdb',
    'dsb': BASE/'dsb/data/dsb-sf1.duckdb',
    'stackoverflow': BASE/'sqlstorm/data/stackoverflow/stackoverflow-dba.duckdb',
    'musicbrainz_spring2026': BASE/'musicbrainz/data/musicbrainz-spring2026.duckdb',
    **{name:BASE/f'effi_sql/data/{name}-base.duckdb' for name in
       ('solar_panel','robot_fault_prediction','polar_equipment')},
}


def literal(text):
    return "'" + str(text).replace("'", "''") + "'"


def ident(text):
    return '"' + text.replace('"','""') + '"'


def checksum(path):
    h=hashlib.sha256()
    with path.open('rb') as source:
        for part in iter(lambda:source.read(4*1024*1024),b''):h.update(part)
    return h.hexdigest()


def without_comments(sql):
    return re.sub(r'/\*.*?\*/|--[^\n]*','',sql,flags=re.S)


def table_definitions(sql):
    # These schema-only upstream files have no SQL string literals containing DDL.
    sql=without_comments(sql)
    return re.findall(r'create\s+table\s+(\w+)\s*\((.*?)\)\s*;',sql,re.I|re.S)


def csv_database(con,name):
    if name=='job':
        schema=BASE/'job/upstream/schema.sql';data=BASE/'job/data/csv';suffix='.csv';delimiter=','
    elif name=='dsb':
        schema=BASE/'dsb/schema.sql';data=BASE/'dsb/data/sf1';suffix='.dat';delimiter='|'
    else:
        schema=BASE/'sqlstorm/data/stackoverflow/schema.sql'
        data=BASE/'sqlstorm/data/stackoverflow/tables/stackoverflow_dba';suffix='.csv';delimiter=','
    notes=[]
    for table,columns in table_definitions(schema.read_text()):
        if table=='dbgen_version':continue
        # DuckDB cannot add PostgreSQL foreign keys after loading. Preserve the
        # supplied primary keys and NOT NULL columns; omit foreign keys explicitly.
        columns=re.sub(r'\breferences\s+\w+\s*\([^)]*\)','',columns,flags=re.I)
        con.execute(f'CREATE TABLE {ident(table)} ({columns})')
        path=data/(table+suffix)
        if not path.exists():raise FileNotFoundError(path)
        quote='' if name=='dsb' else '"'
        escape='' if name=='dsb' else '"' if name=='stackoverflow' else '\\'
        sql=(f'COPY {ident(table)} FROM {literal(path)} '
             f'(FORMAT CSV, HEADER false, DELIMITER {literal(delimiter)}, '
             f'QUOTE {literal(quote)}, ESCAPE {literal(escape)}, '
             "NULL '', ALLOW_QUOTED_NULLS false)")
        count=con.execute(sql).fetchone()[0]
        print(f'{name}: {table}: {count:,} rows',flush=True)
    notes.append('Source column types, primary keys and NOT NULL declarations retained; foreign keys omitted. No additional secondary indexes created.')
    return notes


def sqlite_database(con):
    source=BASE/'musicbrainz/data/musicbrainz-cmudb2026.db'
    con.execute('INSTALL sqlite; LOAD sqlite;')
    con.execute(f'ATTACH {literal(source)} AS homework (TYPE sqlite, READ_ONLY)')
    tables=con.execute("SELECT table_name FROM information_schema.tables WHERE table_catalog='homework' AND table_type='BASE TABLE' ORDER BY table_name").fetchall()
    assert len(tables)==15,len(tables)
    for (table,) in tables:
        con.execute(f'CREATE TABLE {ident(table)} AS SELECT * FROM homework.main.{ident(table)}')
        print(f'musicbrainz: {table}',flush=True)
    con.execute('DETACH homework')
    return ['Native DuckDB tables copied through the SQLite extension; SQLite indexes are not copied.']


def bird_database(con,name):
    source=BASE/f'effi_sql/data/base-table-dumps/{name}_template/{name}_full.sql'
    text=source.read_text()
    # pg_dump puts CREATE TABLE blocks and each complete INSERT on separate lines.
    # Extract these without splitting quoted semicolons inside the INSERT values.
    statements=[m.group(0) for m in re.finditer(
        r'^CREATE TABLE .*?^\);|^INSERT INTO [^\n]+',text,re.M|re.S)]
    # The INSERT branch must stay line-bounded even when the DDL branch spans lines.
    assert statements and any(s.startswith('INSERT INTO') for s in statements)
    for statement in statements:
        statement=re.sub(r'^(CREATE TABLE|INSERT INTO) public\.',r'\1 main.',statement)
        if statement.startswith('CREATE TABLE'):
            statement=re.sub(r'\bjsonb\b','JSON',statement,flags=re.I)
        con.execute(statement)
    return ['Public BIRD base data, not Effi-SQL scaled data. Imported CREATE TABLE and INSERT statements only; PostgreSQL ownership, sequences, defaults, indexes and constraints from ALTER statements are not copied. PostgreSQL jsonb column declarations map to DuckDB JSON.']


def prepare_one(name,args):
    target=DATABASES[name];receipt=target.with_suffix('.load.json')
    if target.exists():
        if not receipt.exists():raise ValueError(f'{target} exists without a load receipt; refusing to replace it')
        metadata=json.loads(receipt.read_text())
        if checksum(target)!=metadata['sha256']:raise ValueError(f'{target} differs from its load receipt')
        print(f'Reusing {name}: {target.relative_to(ROOT)}',flush=True)
        return
    staging=target.with_name(target.stem+'.loading.duckdb')
    if staging.exists():raise ValueError(f'Previous import is incomplete: {staging}; inspect it before retrying')
    target.parent.mkdir(parents=True,exist_ok=True)
    con=duckdb.connect(str(staging),config=resource_config(vars(args)))
    try:
        con.execute('BEGIN')
        if name in ('job','dsb','stackoverflow'):notes=csv_database(con,name)
        elif name=='musicbrainz_spring2026':notes=sqlite_database(con)
        else:notes=bird_database(con,name)
        con.execute('COMMIT')
        con.execute('ANALYZE')
        counts={t:con.execute(f'SELECT count(*) FROM {ident(t)}').fetchone()[0]
                for (t,) in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='main' AND table_catalog=current_database() ORDER BY table_name").fetchall()}
        assert counts and all(value>0 for value in counts.values()),counts
        con.execute('CHECKPOINT')
    except Exception:
        con.close()
        # Only this invocation's newly created staging database is removed.
        # Raw data, existing databases, and source query files are untouched.
        staging.unlink(missing_ok=True)
        raise
    finally:con.close()
    staging.replace(target)
    metadata={'duckdb_version':duckdb.__version__,'dataset':name,'tables':counts,
              'notes':notes,'sha256':checksum(target),'path':str(target.relative_to(BASE))}
    receipt.write_text(json.dumps(metadata,indent=2)+'\n')
    print(f'Prepared {name}: {target.relative_to(ROOT)}',flush=True)


def generate_dsb_queries():
    source=next((BASE/'dsb/data/source').glob('dsb-*'))/'code/tools'
    directory=BASE/'dsb/queries/sf1-seed997'
    receipt=directory/'generation.json'
    if receipt.exists():
        for item in json.loads(receipt.read_text())['files']:
            if checksum(directory/item['name'])!=item['sha256']:
                raise ValueError('Generated DSB query changed; refusing to overwrite it')
        return
    flags='-g -Wall -fcommon'
    if sys.platform=='darwin':
        flags+=' -DMAXINT=INT_MAX -Wno-error=implicit-function-declaration -Wno-error=implicit-int'
    with (BASE/'dsb/data/query-build.log').open('w') as log:
        subprocess.run(['make','-j4','dsqgen','LINUX_CFLAGS='+flags],cwd=source,
                       stdout=log,stderr=subprocess.STDOUT,check=True)
    directory.mkdir(parents=True,exist_ok=True)
    metadata=[]
    templates=sorted((BASE/'dsb/upstream/query_templates_pg').glob('agg_queries/query*.tpl'))
    templates+=sorted((BASE/'dsb/upstream/query_templates_pg').glob('multi_block_queries/query*.tpl'))
    assert len(templates)==37
    for template in templates:
        temporary=BASE/'dsb/data/query-generation'/template.stem
        temporary.mkdir(parents=True,exist_ok=True)
        # The legacy tool has short fixed-size parameter buffers. Relative paths
        # also keep its invocation portable across checkout locations.
        command=['./dsqgen','-output_dir',os.path.relpath(temporary,source),'-streams','1',
                 '-directory',os.path.relpath(template.parent,source),'-template',template.name,
                 '-dialect','postgres','-scale','1','-rngseed','997','-param_dist','uniform','-quiet','Y']
        subprocess.run(command,cwd=source,capture_output=True,text=True,check=True)
        data=(temporary/'query_0.sql').read_bytes()
        assert data.strip(),template
        target=directory/(template.stem+'.sql')
        if target.exists() and target.read_bytes()!=data:raise ValueError(f'Refusing to replace {target}')
        target.write_bytes(data)
        metadata.append({'name':target.name,'sha256':checksum(target),
                         'template':str(template.relative_to(BASE)),'template_sha256':checksum(template),
                         'command':command})
    receipt.write_text(json.dumps({'scale_factor':1,'seed':997,'parameter_distribution':'uniform',
        'source_revision':'ec9a156ceee923db1114cbe388f6183b53d49787',
        'distribution_sha256':checksum(source/'tpcds.idx'),'files':metadata},indent=2)+'\n')
    print('Generated 37 DSB query instances at dsb/queries/sf1-seed997/',flush=True)


def worker(output,database,sql,settings):
    con=None
    try:
        con=duckdb.connect(database,read_only=True,config={
            **resource_config(settings),'enable_external_access':'false'})
        statements=con.extract_statements(sql)
        if not statements or any(str(s.type)!='StatementType.SELECT' for s in statements):
            output.put({'status':'unsupported_statement','error':'Only SELECT/WITH query files are benchmarked.'})
            return
        samples=[];rows_per_run=[]
        for iteration in range(settings['warmup']+settings['repeats']):
            expired=threading.Event()
            def interrupt():
                expired.set();con.interrupt()
            timer=None
            if settings['timeout'] is not None:
                timer=threading.Timer(settings['timeout'],interrupt);timer.daemon=True
                timer.start()
            start=time.perf_counter()
            try:
                count=0
                # Measure the entire file and drain every SELECT result, including
                # multi-statement TPC-DS query files. Startup/loading are excluded.
                for statement in statements:
                    con.execute(statement)
                    while batch:=con.fetchmany(10000):count+=len(batch)
                elapsed=(time.perf_counter()-start)*1000
                if expired.is_set():raise TimeoutError('Execution deadline exceeded')
            except Exception as error:
                output.put({'status':'timeout' if expired.is_set() else 'error',
                            'error':str(error),'phase':'warmup' if iteration<settings['warmup'] else 'measured',
                            'samples_ms':samples})
                return
            finally:
                if timer is not None:timer.cancel();timer.join()
            if iteration>=settings['warmup']:
                samples.append(elapsed);rows_per_run.append(count)
        output.put({'status':'ok','samples_ms':samples,'median_ms':statistics.median(samples),
                    'min_ms':min(samples),'max_ms':max(samples),'rows_per_run':rows_per_run})
    except Exception as error:output.put({'status':'error','error':str(error)})
    finally:
        if con is not None:con.close()


def database_for(row):
    if row['dataset']=='sqlstorm':return DATABASES.get(row['schema'])
    if row['dataset']=='effi_sql':return DATABASES.get(row['schema'])
    if row['dataset']=='musicbrainz':return DATABASES['musicbrainz_spring2026']
    return DATABASES.get(row['dataset'])


def run(args):
    if args.query_dir:
        if not args.database:raise SystemExit('--query-dir requires --database')
        rows=[{'dataset':args.dataset,'id':p.stem,'kind':'query','path':str(p.resolve()),
               'sha256':checksum(p)} for p in sorted(Path(args.query_dir).glob('*.sql'))]
    else:
        rows=[json.loads(s) for s in (BASE/'catalog.jsonl').read_text().splitlines()]
        rows=[r for r in rows if r['dataset']==args.dataset]
        if args.dataset=='dsb':
            concrete=[]
            for row in rows:
                path=BASE/'dsb/queries/sf1-seed997'/(Path(row['path']).stem+'.sql')
                if path.exists():
                    row={**row,'template_path':row['path'],'path':str(path.relative_to(BASE)),
                         'sha256':checksum(path),'kind':'query','generator_seed':997}
                concrete.append(row)
            rows=concrete
        if args.dataset=='musicbrainz' and not args.include_sqlite_variants:
            rows=[r for r in rows if r['dialect']=='duckdb' or '/q1_' in r['id']]
    if args.query:rows=[r for r in rows if re.search(args.query,r['id'])]
    if args.limit:rows=rows[:args.limit]
    if not rows:raise SystemExit('No matching query files')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    directory=Path(args.output) if args.output else BASE/'results'/f'{args.dataset}-{stamp}'
    directory.mkdir(parents=True,exist_ok=False)
    settings={k:getattr(args,k) for k in ('threads','memory','spill','warmup','repeats','timeout')}
    metadata={'duckdb_version':duckdb.__version__,
        'platform':platform.platform(),'settings':settings,'dataset':args.dataset,
        'queries_requested':len(rows),'timing_scope':'wall clock SQL execution/planning plus draining all result rows; excludes connection startup and data loading; warm OS/engine caches after warmup',
        'compatibility_sha256':checksum(MANIFEST),'sql_changed':False}
    (directory/'run.json').write_text(json.dumps(metadata,indent=2)+'\n')
    context=mp.get_context('spawn');results=[]
    with (directory/'results.jsonl').open('w') as output:
        for index,row in enumerate(rows,1):
            database=Path(args.database).resolve() if args.database else database_for(row)
            reason=None
            if row.get('kind')=='template':reason='template_requires_parameter_generation'
            elif args.dataset=='duckdb' and not args.database:reason='requires_per_workload_setup_use_native_duckdb_runner'
            elif database is None or not database.is_file():reason='database_not_prepared'
            result={'dataset':row['dataset'],'id':row['id'],'query_sha256':row['sha256'],
                    'database':str(database.relative_to(ROOT) if database and database.is_relative_to(ROOT) else database),
                    'query_path':row['path']}
            if reason:result.update(status='skipped',error=reason)
            else:
                path=Path(row['path']);path=path if path.is_absolute() else BASE/path
                sql,notes=compatible_sql(path.read_text(),path)
                result.update(executed_sql=sql,executed_sha256=hashlib.sha256(sql.encode()).hexdigest(),
                              compatibility_notes='; '.join(notes))
                if notes:metadata['sql_changed']=True
                channel=context.Queue()
                process=context.Process(target=worker,args=(channel,str(database),sql,settings))
                process.start()
                process.join(None if args.timeout is None else args.timeout*(args.warmup+args.repeats)+15)
                if process.is_alive():
                    process.terminate();process.join();result.update(status='timeout',error='Worker exceeded its outer deadline')
                else:
                    try:result.update(channel.get(timeout=1))
                    except queue.Empty:result.update(status='error',error=f'Worker exited without results: {process.exitcode}')
                channel.close()
            results.append(result);output.write(json.dumps(result)+'\n');output.flush()
            detail=f'{result["median_ms"]:.3f} ms' if result['status']=='ok' else result.get('error','')[:160]
            print(f'{index}/{len(rows)} {row["id"]}: {result["status"]} {detail}',flush=True)
    (directory/'run.json').write_text(json.dumps(metadata,indent=2)+'\n')
    fields=['dataset','id','status','median_ms','min_ms','max_ms','database','error','query_sha256','executed_sha256','compatibility_notes']
    with (directory/'results.csv').open('w',newline='') as output:
        writer=csv.DictWriter(output,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(results)
    counts={status:sum(r['status']==status for r in results) for status in sorted({r['status'] for r in results})}
    (directory/'summary.json').write_text(json.dumps(counts,indent=2)+'\n')
    print(f'Results: {directory}\nCoverage: {counts}')
    if not any(r['status']=='ok' for r in results):raise SystemExit(2)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    prepare=sub.add_parser('prepare',help='Import raw data into native DuckDB files once')
    prepare.add_argument('--datasets',nargs='+',choices=['job','dsb','stackoverflow','effi_sql'],
                         default=['job','dsb','stackoverflow','effi_sql'])
    prepare.add_argument('--threads',type=int,help='Engine threads; default: DuckDB automatic')
    prepare.add_argument('--memory',default=UNLIMITED_MEMORY)
    prepare.add_argument('--spill',default='-1',help='Temporary disk budget; default: unlimited')
    bench=sub.add_parser('run',help='Benchmark original SQL files and record compatibility failures')
    bench.add_argument('--dataset',required=True,choices=['tpch','tpcds','job','dsb','sqlstorm','effi_sql','duckdb'])
    bench.add_argument('--database',help='Override the database for a custom query directory or an individual fixture')
    bench.add_argument('--query-dir',help='Use concrete .sql files, e.g. generated DSB queries')
    bench.add_argument('--query',help='Regular expression selecting catalog query IDs')
    bench.add_argument('--limit',type=int)
    bench.add_argument('--threads',type=int,help='Engine threads; default: DuckDB automatic')
    bench.add_argument('--memory',default=UNLIMITED_MEMORY)
    bench.add_argument('--spill',default='-1',help='Temporary disk budget; default: unlimited')
    bench.add_argument('--warmup',type=int,default=1);bench.add_argument('--repeats',type=int,default=3)
    bench.add_argument('--timeout',type=float,help='Optional seconds per execution, including result fetching; default: no deadline')
    bench.add_argument('--include-sqlite-variants',action='store_true')
    bench.add_argument('--output',help='New directory for JSONL/CSV/metadata results')
    args=parser.parse_args()
    if args.threads is not None and args.threads<1:parser.error('--threads must be positive')
    if args.action=='prepare':
        for name in args.datasets:
            expanded=['solar_panel','robot_fault_prediction','polar_equipment'] if name=='effi_sql' else ['musicbrainz_spring2026'] if name=='musicbrainz' else [name]
            for target in expanded:prepare_one(target,args)
            if name=='dsb':generate_dsb_queries()
    else:
        if args.warmup<0 or args.repeats<1 or (args.timeout is not None and args.timeout<=0):parser.error('Invalid repetition or timeout setting')
        if args.limit is not None and args.limit<1:parser.error('--limit must be positive')
        run(args)


if __name__=='__main__':main()
