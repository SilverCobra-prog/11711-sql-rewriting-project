# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3", "boto3>=1.40", "botocore[crt]>=1.40"]
# ///
"""Prepare and generate a single SQL-only Bedrock rewrite per unique query."""
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import threading
import time

import duckdb
from duckdb_compat import compatible_sql, MANIFEST
from execute_all_queries import BASE, ROOT, jobs, checksum
from query_diagnostics import save

INSTRUCTION="""Optimize the following SQL for DuckDB execution efficiency.
Preserve its complete results: duplicate rows, NULL behavior, output columns and
types, multiple result sets, and ordering where specified. Do not assume any
schema constraints, indexes, row counts, statistics, or data distribution beyond
what the SQL itself states. Do not change file paths or add limits or filters
that alter the results. Return only the complete rewritten SQL, without Markdown
or explanation. Use only read-only SELECT/WITH or EXPLAIN statements.
You have no tools, examples, execution feedback, or additional database context.
"""


VERIFIED_MODELS={
    'mistral.ministral-3-14b-instruct':{
        'name':'Ministral 3 14B','parameters_billion':14,
        'source':'https://docs.mistral.ai/models/ministral-3-14b-25-12'},
    'mistral.magistral-small-2509':{
        'name':'Magistral Small 2509','parameters_billion':24,
        'source':'https://huggingface.co/mistralai/Magistral-Small-2509'},
}


def digest(value):return hashlib.sha256(value.encode()).hexdigest()


def request_for(sql,max_tokens):
    # Intentionally no dataset, schema, ID, plans, timings, or reference answer.
    return {'messages':[{'role':'user','content':[{'text':INSTRUCTION+'\n<sql>\n'+sql+'\n</sql>'}]}],
            'inferenceConfig':{'temperature':0.0,'maxTokens':max_tokens}}


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def prepare(directory,max_tokens):
    directory.mkdir(parents=True,exist_ok=True)
    meta_path=directory/'prepare.json'
    if meta_path.exists():raise ValueError('Inputs already exist; use them unchanged or choose a new work directory')
    tasks=jobs();requests={};manifest=[]
    for task in tasks:
        sql,notes=compatible_sql(task['sql'],task['executed_path'])
        request=request_for(sql,max_tokens);key=digest(json.dumps(request,sort_keys=True))
        requests.setdefault(key,{'request_key':key,'input_sql':sql,'input_sha256':digest(sql),'request':request})
        manifest.append({'query_index':task['query_index'],'dataset':task['dataset'],
                         'query_id':task['query_id'],'role':task['role'],'request_key':key,
                         'input_sha256':digest(sql),'compatibility_notes':notes,'task':task})
    for name,records in [('inputs.jsonl',manifest),('requests.jsonl',requests.values())]:
        with (directory/name).open('w') as output:
            for row in records:output.write(json.dumps(row)+'\n')
    metadata={'prepared_utc':datetime.now(timezone.utc).isoformat(),'queries':len(tasks),
              'unique_model_requests':len(requests),'catalog_sha256':checksum(BASE/'catalog.jsonl'),
              'compatibility_sha256':checksum(MANIFEST),'runner_sha256':checksum(Path(__file__)),
              'instruction':INSTRUCTION,'max_output_tokens':max_tokens,'temperature':0,
              'max_input_sql_characters':max(len(r['input_sql']) for r in requests.values()),
              'policy':'One candidate, SQL only, no tool use, examples, schema, statistics, profiles, timing, repair loop or feedback. Exact duplicate prompts share one response.',
              'input_form':'Generated DSB SQL and the same compatibility edits as the baseline, before machine-specific fixture path localization.',
              'timing_note':'Generation latency is separate from DuckDB execution. Execution success does not establish result equivalence.'}
    for name in ('inputs.jsonl','requests.jsonl'):metadata[name+'_sha256']=checksum(directory/name)
    save(meta_path,metadata)
    print(json.dumps({k:metadata[k] for k in ('queries','unique_model_requests','max_input_sql_characters')},indent=2))


def extract_candidate(response,con,input_sql=None):
    if response.get('stopReason') not in ('end_turn','stop_sequence'):
        raise ValueError('Incomplete model response: '+str(response.get('stopReason')))
    blocks=response['output']['message']['content']
    if any('toolUse' in b for b in blocks):raise ValueError('Unexpected model tool request')
    text=''.join(b['text'] for b in blocks if 'text' in b).strip()
    fence=re.fullmatch(r'```(?:sql)?\s*\n([\s\S]*?)\n```',text,re.I)
    sql=fence[1].strip() if fence else text
    statements=con.extract_statements(sql)
    if not statements or any(str(s.type) not in ('StatementType.SELECT','StatementType.EXPLAIN') for s in statements):
        raise ValueError('Model output is empty or includes a non-read-only statement')
    for statement in statements:
        if str(statement.type)=='StatementType.EXPLAIN':
            inner=re.sub(r'^\s*EXPLAIN\s*','',statement.query,flags=re.I)
            for _ in range(2):
                inner=re.sub(r'^\s*ANALYZE\s+','',inner,flags=re.I)
                inner=re.sub(r'^\s*\([^)]*\)\s*','',inner)
            nested=con.extract_statements(inner)
            if len(nested)!=1 or str(nested[0].type)!='StatementType.SELECT':
                raise ValueError('EXPLAIN may only wrap a read-only SELECT')
    if input_sql is not None:
        try:original=con.extract_statements(input_sql)
        except duckdb.Error:original=None
        if original is not None and [str(s.type) for s in original]!=[str(s.type) for s in statements]:
            raise ValueError('Rewrite changed the number or type of result-producing statements')
        if original is None and any(str(s.type)!='StatementType.SELECT' for s in statements):
            raise ValueError('An unparseable source cannot be replaced with EXPLAIN output')
    return sql


def consume_concurrently(rows,produce,consume,workers,stop_event=None):
    """Workers persist responses; the calling thread alone consumes/benchmarks them."""
    executor=ThreadPoolExecutor(max_workers=workers,thread_name_prefix='bedrock-rewrite')
    abort=threading.Event()
    def produce_unless_stopped(row):
        if abort.is_set() or (stop_event is not None and stop_event.is_set()):return None
        return produce(row)
    futures={executor.submit(produce_unless_stopped,row):row for row in rows}
    try:
        for future in as_completed(futures):
            result=future.result()
            if stop_event is not None and stop_event.is_set():break
            if result is not None:consume(futures[future],result)
    finally:
        # Finish and persist in-flight responses, but never launch queued calls after stopping.
        abort.set()
        executor.shutdown(wait=True,cancel_futures=True)


def generate(directory,model_id,region,profile,limit,on_response=None,request_keys=None,
             workers=1,on_saved=None,stop_event=None,allow_runner_upgrade=False):
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError
    if model_id not in VERIFIED_MODELS or VERIFIED_MODELS[model_id]['parameters_billion']>32:
        raise ValueError('Model must have a verified parameter count of at most 32B')
    prepared=json.loads((directory/'prepare.json').read_text())
    for name in ('inputs.jsonl','requests.jsonl'):
        if checksum(directory/name)!=prepared[name+'_sha256']:raise ValueError(f'Prepared input changed: {name}')
    # Never silently substitute a different model or an inference profile.
    config={'model_id':model_id,'region':region,'profile':profile,
            'model':VERIFIED_MODELS[model_id],'maximum_parameters_billion':32,
            'prepared_requests_sha256':prepared['requests.jsonl_sha256'],
            'runner_sha256':checksum(Path(__file__))}
    config_path=directory/'generation.json'
    if config_path.exists():
        existing=json.loads(config_path.read_text())
        changed=[key for key,value in config.items() if existing[key]!=value]
        if changed:
            if any((directory/'responses').glob('*.json')) and not (allow_runner_upgrade and changed==['runner_sha256']):
                raise ValueError('Generation resume differs: '+', '.join(changed))
            history=directory/'history';history.mkdir(exist_ok=True)
            save(history/f'generation-runner-upgrade-{time.time_ns()}.json',existing)
            save(config_path,{**config,'started_utc':datetime.now(timezone.utc).isoformat()})
    else:save(config_path,{**config,'started_utc':datetime.now(timezone.utc).isoformat()})
    session=boto3.Session(profile_name=profile,region_name=region)
    client=session.client('bedrock-runtime',config=Config(
        retries={'total_max_attempts':5,'mode':'adaptive'},connect_timeout=10,read_timeout=900))
    request_rows=read_jsonl(directory/'requests.jsonl')
    responses=directory/'responses';responses.mkdir(exist_ok=True)
    seen={p.stem for p in responses.glob('*.json')}
    selected=[r for r in request_rows if request_keys is None or r['request_key'] in request_keys]
    pending=[r for r in selected if on_response is not None or r['request_key'] not in seen]
    if limit is not None:pending=pending[:limit]
    def produce(row):
        key=row['request_key'];start=time.perf_counter()
        try:response=client.converse(modelId=model_id,**row['request'])
        except client.exceptions.ValidationException as error:
            message=str(error)
            if not any(word in message.lower() for word in ('context length','context window','input length','too many tokens','maximum sequence','too long','input tokens')):raise
            record={'request_key':key,'model_id':model_id,
                'generation_ms':(time.perf_counter()-start)*1000,'status':'invalid_generation',
                'input_sha256':row['input_sha256'],'error':message,'error_response':error.response}
        else:
            record={'request_key':key,'model_id':model_id,'generation_ms':(time.perf_counter()-start)*1000,
                'received_utc':datetime.now(timezone.utc).isoformat(),'response':response,
                'input_sha256':row['input_sha256']}
            with duckdb.connect() as con:
                try:
                    record['candidate_sql']=extract_candidate(response,con,row['input_sql'])
                    record['candidate_sha256']=digest(record['candidate_sql']);record['status']='generated'
                except (ValueError,duckdb.Error) as error:
                    record.update(status='invalid_generation',error=str(error))
        save(responses/f'{key}.json',record)
        if on_saved is not None:on_saved(row,record)
        return record

    def consume(row,record):
        seen.add(row['request_key'])
        save(directory/'generation_progress.json',{'requests_finished':len(list(responses.glob('*.json'))),
             'requests_total':len(request_rows),'generation_workers':workers,
             'latest_status':record['status'],'updated_utc':datetime.now(timezone.utc).isoformat()})
        print(f'{len(seen)}/{len(request_rows)} {record["status"]}',flush=True)
        if on_response is not None:on_response(row,record)

    cached=[row for row in pending if row['request_key'] in seen]
    for row in cached:
        if stop_event is not None and stop_event.is_set():break
        record=json.loads((responses/(row['request_key']+'.json')).read_text())
        if on_saved is not None:on_saved(row,record)
        if on_response is not None:on_response(row,record)
    try:
        if stop_event is None or not stop_event.is_set():
            consume_concurrently([row for row in pending if row['request_key'] not in seen],
                produce,consume,workers,stop_event)
    except ClientError as error:
        save(directory/'generation_error.json',{'model_id':model_id,'region':region,
             'failed_utc':datetime.now(timezone.utc).isoformat(),'operation':'Converse',
             'error':error.response.get('Error',{}),'response_metadata':error.response.get('ResponseMetadata',{}),
             'successful_model_responses':len(list(responses.glob('*.json')))})
        raise
    export_candidates(directory)


def export_candidates(directory):
    rows=read_jsonl(directory/'inputs.jsonl');sql_dir=directory/'sql';sql_dir.mkdir(exist_ok=True)
    statuses=Counter()
    with (directory/'rewrites.jsonl').open('w') as output:
        for row in rows:
            response_file=directory/'responses'/(row['request_key']+'.json')
            record={k:v for k,v in row.items() if k!='task'}
            if response_file.exists():
                response=json.loads(response_file.read_text());record.update(response)
                record.pop('response',None)
                if response['status']=='generated':
                    path=sql_dir/f'{row["query_index"]:06d}.sql';path.write_text(response['candidate_sql'])
                    record['candidate_path']=str(path.resolve())
            else:record['status']='pending'
            statuses[record['status']]+=1;output.write(json.dumps(record)+'\n')
    save(directory/'rewrites.summary.json',{'queries':len(rows),'status':dict(statuses),
         'result_equivalence':'not_checked','note':'Generation and parsing are not evidence of semantic equivalence or speedup.'})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-dir',type=Path,default=BASE/'results/ministral-14b-blind-pass1')
    sub=parser.add_subparsers(dest='action',required=True)
    prep=sub.add_parser('prepare');prep.add_argument('--max-output-tokens',type=int,default=8192)
    gen=sub.add_parser('generate');gen.add_argument('--model-id',required=True)
    gen.add_argument('--region',default='us-east-1');gen.add_argument('--profile');gen.add_argument('--limit',type=int)
    sub.add_parser('export')
    args=parser.parse_args();directory=args.work_dir.resolve()
    if args.action=='prepare':
        if args.max_output_tokens<1:parser.error('Output token budget must be positive')
        prepare(directory,args.max_output_tokens)
    elif args.action=='generate':
        from botocore.exceptions import ClientError
        try:generate(directory,args.model_id,args.region,args.profile,args.limit)
        except ClientError as error:
            print(str(error),file=sys.stderr)
            return 1
    else:export_candidates(directory)
    return 0


if __name__=='__main__':sys.exit(main())
