# /// script
# requires-python = ">=3.13,<3.14"
# dependencies = ["mlx-vlm==0.6.8", "duckdb==1.4.3", "opencv-python==4.12.0.88", "numpy==2.2.6"]
# ///
"""Generate one SQL-only rewrite per unique input using pinned local Qwen MLX weights."""
import argparse
from collections import Counter,defaultdict
from datetime import datetime,timezone
import gc
import importlib.metadata
import json
import platform
from pathlib import Path
import signal
import sys
import threading
import time

import duckdb
from benchmark_duckdb import BASE,checksum
from blind_rewrite_pass import INSTRUCTION,digest,read_jsonl,extract_candidate,export_candidates
from query_diagnostics import save

MODEL='mlx-community/Qwen3.8-27B-4bit'
REVISION='b935172e4bb5dcd0543774a34748fb92422e3027'
BASE_MODEL='Qwen/Qwen3.8-27B'


def local_request(sql,prefill_step_size=512):
    return {'model_id':MODEL,'model_revision':REVISION,
        'messages':[{'role':'user','content':INSTRUCTION+'\n<sql>\n'+sql+'\n</sql>'}],
        'temperature':0.0,'max_tokens':8192,'enable_thinking':False,'prefill_step_size':prefill_step_size}


def prepare(directory):
    if (directory/'prepare.json').exists():return
    parent=BASE/'results/ministral-14b-blind-pass1';meta=json.loads((parent/'prepare.json').read_text())
    for name in ('inputs.jsonl','requests.jsonl'):
        if checksum(parent/name)!=meta[name+'_sha256']:raise ValueError('Original input manifest changed')
    source={r['request_key']:r for r in read_jsonl(parent/'requests.jsonl')}
    rows=[];requests={}
    for row in read_jsonl(parent/'inputs.jsonl'):
        sql=source[row['request_key']]['input_sql'];request=local_request(sql)
        key=digest(json.dumps(request,sort_keys=True))
        rows.append({**row,'request_key':key})
        requests.setdefault(key,{'request_key':key,'input_sql':sql,'input_sha256':digest(sql),'request':request})
    directory.mkdir(parents=True,exist_ok=True)
    if (directory/'inputs.jsonl').exists():
        history=directory/'history';history.mkdir(exist_ok=True)
        (directory/'inputs.jsonl').replace(history/'inputs-before-local-selection.jsonl')
    for name,records in [('inputs.jsonl',rows),('requests.jsonl',requests.values())]:
        with (directory/name).open('w') as target:
            for row in records:target.write(json.dumps(row)+'\n')
    save(directory/'prepare.json',{'queries':len(rows),'unique_model_requests':len(requests),
        'catalog_sha256':meta['catalog_sha256'],'instruction':INSTRUCTION,
        'model_id':MODEL,'model_revision':REVISION,'base_model_id':BASE_MODEL,
        'base_model_revision':'37561816e66b5b9153b1b64c10968c18c1e6f4a0',
        'quantization_bits':4,'maximum_parameters_billion':32,'documented_parameters_billion':27,
        'prepared_utc':datetime.now(timezone.utc).isoformat(),
        **{name+'_sha256':checksum(directory/name) for name in ('inputs.jsonl','requests.jsonl')}})


def download_model(directory,model_path):
    from huggingface_hub import snapshot_download
    marker=directory/'model_download.json'
    if marker.exists():
        receipt=json.loads(marker.read_text())
        if receipt['model_id']!=MODEL or receipt['revision']!=REVISION:raise ValueError('Model selection changed')
        if all((model_path/name).is_file() and (model_path/name).stat().st_size==size for name,size in receipt['files'].items()):return
    snapshot_download(repo_id=MODEL,revision=REVISION,local_dir=model_path,max_workers=4)
    files={p.name:p.stat().st_size for p in model_path.iterdir() if p.is_file()}
    save(marker,{'model_id':MODEL,'revision':REVISION,'files':files,
        'config_sha256':checksum(model_path/'config.json'),'completed_utc':datetime.now(timezone.utc).isoformat()})


def generate_local(directory,model_path,limit=None,public_path=None):
    import mlx.core as mx
    from mlx_vlm import load,generate
    prepared=json.loads((directory/'prepare.json').read_text())
    for name in ('inputs.jsonl','requests.jsonl'):
        if checksum(directory/name)!=prepared[name+'_sha256']:raise ValueError('Prepared inputs changed')
    requests=read_jsonl(directory/'requests.jsonl')
    prefill_sizes={r['request']['prefill_step_size'] for r in requests}
    if len(prefill_sizes)!=1:raise ValueError('Mixed prefill settings in one run')
    config={'model_id':MODEL,'revision':REVISION,'runner_sha256':checksum(Path(__file__)),
        'python_version':platform.python_version(),
        'mlx_vlm_version':importlib.metadata.version('mlx-vlm'),'mlx_version':importlib.metadata.version('mlx'),
        'temperature':0.0,'max_output_tokens':8192,'enable_thinking':False,'prefill_step_size':next(iter(prefill_sizes)),
        'requests_sha256':prepared['requests.jsonl_sha256']}
    config_path=directory/'generation.json'
    if config_path.exists() and json.loads(config_path.read_text())!=config:raise ValueError('Qwen generation resume differs')
    save(config_path,config)
    by_request=defaultdict(list)
    for row in read_jsonl(directory/'inputs.jsonl'):by_request[row['request_key']].append(row)
    responses=directory/'responses';responses.mkdir(exist_ok=True)
    pending=[r for r in requests if not (responses/(r['request_key']+'.json')).exists()]
    if limit is not None:pending=pending[:limit]
    if not pending:export_candidates(directory);return 0
    stopping=threading.Event()
    signal.signal(signal.SIGINT,lambda *_:stopping.set());signal.signal(signal.SIGTERM,lambda *_:stopping.set())
    progress=directory/'generation_progress.json';public=public_path or BASE/'qwen3_8_27b.status.json'
    def publish(status,**extra):
        record={'status':status,'model_id':MODEL,'revision':REVISION,'queries':prepared['queries'],
            'unique_requests':len(requests),'responses_saved':len(list(responses.glob('*.json'))),
            'updated_utc':datetime.now(timezone.utc).isoformat(),**extra}
        save(progress,record)
        existing=json.loads(public.read_text()) if public.exists() else {}
        save(public,{**existing,**record,'execution_route':'local_4bit_mlx',
            'model_revision':REVISION,'base_model_id':BASE_MODEL,
            'base_model_revision':'37561816e66b5b9153b1b64c10968c18c1e6f4a0','quantization_bits':4,
            'planned_model_role':'New blind SQL rewrite pass, confirmed by user',
            'local_weights_downloaded':True})
    publish('loading_model');print('Loading pinned Qwen 27B 4-bit model.',flush=True)
    model,processor=load(str(model_path),trust_remote_code=False)
    tokenizer=processor.tokenizer if hasattr(processor,'tokenizer') else processor
    sql_dir=directory/'sql';sql_dir.mkdir(exist_ok=True)
    try:
        with duckdb.connect() as con:
            for row in pending:
                if stopping.is_set():break
                key=row['request_key'];request=row['request']
                prompt=tokenizer.apply_chat_template(request['messages'],tokenize=False,
                    add_generation_prompt=True,enable_thinking=False)
                tokens=len(tokenizer.encode(prompt))
                publish('generating',running_request_key=key,prompt_tokens=tokens)
                start=time.perf_counter()
                record={'request_key':key,'model_id':MODEL,'base_model_id':BASE_MODEL,
                    'model_revision':REVISION,'input_sha256':row['input_sha256']}
                fatal_error=None
                try:
                    if tokens+request['max_tokens']>262144:raise ValueError('Input plus output budget exceeds model context; input not truncated')
                    output=generate(model,processor,prompt,max_tokens=request['max_tokens'],
                        temperature=request['temperature'],prefill_step_size=request['prefill_step_size'],
                        enable_thinking=False,verbose=False)
                    stop='end_turn' if output.finish_reason=='stop' else 'max_tokens' if output.finish_reason=='length' else 'unknown'
                    response={'stopReason':stop,'output':{'message':{'content':[{'text':output.text}]}},
                        'usage':{'inputTokens':output.prompt_tokens,'outputTokens':output.generation_tokens,
                                 'totalTokens':output.total_tokens}}
                    record.update(response=response,generation_ms=(time.perf_counter()-start)*1000,
                        prompt_tokens_per_second=output.prompt_tps,generation_tokens_per_second=output.generation_tps,
                        peak_model_memory_gb=output.peak_memory,finish_reason=output.finish_reason)
                    candidate=extract_candidate(response,con,row['input_sql'])
                    record.update(status='generated',candidate_sql=candidate,candidate_sha256=digest(candidate))
                except (ValueError,duckdb.Error) as error:
                    record.update(status='invalid_generation',error=str(error))
                except Exception as error:
                    # A poisoned Metal context must not turn every remaining request into a failure.
                    record.update(status='generation_error',error=str(error))
                    fatal_error=str(error)
                record.setdefault('generation_ms',(time.perf_counter()-start)*1000)
                record['received_utc']=datetime.now(timezone.utc).isoformat();save(responses/(key+'.json'),record)
                if record['status']=='generated':
                    for task in by_request[key]:(sql_dir/f'{task["query_index"]:06d}.sql').write_text(record['candidate_sql'])
                print(f'{len(list(responses.glob("*.json")))}/{len(requests)} {record["status"]}; {record["generation_ms"]/1000:.2f}s',flush=True)
                if fatal_error is not None:
                    publish('needs_attention',error=fatal_error)
                    return 1
                mx.clear_cache()
    finally:
        del model,processor;gc.collect();mx.clear_cache();export_candidates(directory)
    complete=all((responses/(r['request_key']+'.json')).exists() for r in requests)
    publish('generation_complete' if complete else 'stopped' if stopping.is_set() else 'smoke_complete')
    return 130 if stopping.is_set() else 0


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['prepare','download','generate'])
    parser.add_argument('--work-dir',type=Path,default=BASE/'results/qwen3_8-27b-pass1')
    parser.add_argument('--model-dir',type=Path,default=BASE/'results/models/Qwen3.8-27B-4bit')
    parser.add_argument('--limit',type=int)
    parser.add_argument('--public-status',type=Path)
    args=parser.parse_args()
    if args.limit is not None and args.limit<1:parser.error('Limit must be positive')
    directory=args.work_dir.resolve();prepare(directory)
    if args.action=='prepare':return 0
    download_model(directory,args.model_dir.resolve())
    if args.action=='download':return 0
    return generate_local(directory,args.model_dir.resolve(),args.limit,args.public_status)


if __name__=='__main__':sys.exit(main())
