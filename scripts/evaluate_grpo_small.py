# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""CPU-only validation of the frozen small GRPO experiment; no test-set access."""
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import statistics
import re
import sys
import tempfile
import time

from grpo_common import ROOT, BASE, MODEL, REVISION, checksum, read_jsonl, digest
from grpo_small_common import VERSION, EVALUATIONS, ARMS, load_frozen, save
from result_equivalence import compare_results
from query_diagnostics import process_sample
sys.path.insert(0,str(ROOT/'duckrl'))
from duckrl import db, env


def paired(cur, original, rewrite):
    _,warm=env._run(cur, original, 60)
    limit=4*warm
    def rewritten(deadline):
        try:return env._run(cur,rewrite,deadline)
        except Exception as error:
            if type(error).__name__=='InterruptException':raise TimeoutError('Rewrite exceeded 4x measured original runtime') from error
            raise
    rewritten(limit)
    times = {'original': [], 'rewrite': []}
    before = process_sample()
    for i in range(5):
        order = [('original',original),('rewrite',rewrite)]
        for label,sql in (reversed(order) if i%2 else order):
            deadline=4*statistics.median(times['original'])/1000 if times['original'] else limit
            _, seconds = rewritten(deadline) if label=='rewrite' else env._run(cur, sql, 60)
            times[label].append(seconds*1000)
    after = process_sample()
    a,b=statistics.median(times['original']),statistics.median(times['rewrite'])
    elapsed=after['monotonic']-before['monotonic']
    cpu=sum(after[k]-before[k] for k in ['cpu_user_seconds','cpu_system_seconds'])
    return {'original_median_ms':a,'rewrite_median_ms':b,'speedup':a/b,'samples_ms':times,'rewrite_timeout_factor':4,
        'paired_measurement_wall_seconds':elapsed,'paired_process_cpu_seconds':cpu,
        'paired_process_cpu_utilization_percent':100*cpu/elapsed,
        'paired_process_disk_read_bytes':after.get('disk_read_bytes',0)-before.get('disk_read_bytes',0),
        'paired_process_disk_write_bytes':after.get('disk_write_bytes',0)-before.get('disk_write_bytes',0)}


def check(source, candidate, sets, output):
    record={'equivalence_status':'not_verified','status':'not_verified'}
    if source['sql'].strip()==candidate.strip():
        record.update(equivalence_status='equivalent',equivalence_method='exact_sql_identity')
    else:
        record['equivalence_method']='exact_output_multiset_schema_and_order_on_dev_and_variants'
        for path in [sets['dev'],*sets['verify']]:
            with tempfile.TemporaryDirectory(prefix='pilot-equivalence-') as temporary:
                result=compare_results(env._db(path).cursor(),source['sql'],candidate,temporary)
            if result['equivalence_status']!='equivalent':
                record.update(equivalence_status=result['equivalence_status'],reason=result['equivalence_reason'],failed_database=Path(path).name)
                return record
        record['equivalence_status']='equivalent'
    dev_cur=env._db(sets['dev']).cursor()
    record['trivial_ast'] = env._strip_locations(env.parse_select(dev_cur, source['sql'])) == env._strip_locations(env.parse_select(dev_cur, candidate))
    cur=env._db(sets['timing']).cursor()
    record['plan_changed']=env.plan_fingerprint(cur,source['sql'])!=env.plan_fingerprint(cur,candidate)
    try:record.update(paired(cur,source['sql'],candidate),status='ok')
    except TimeoutError as error:
        record.update(status='timeout',reason=str(error),rewrite_timeout_factor=4)
        return record  # Preserve the already-completed equivalence finding.
    for label,sql in [('original',source['sql']),('rewrite',candidate)]:
        deadline=60 if label=='original' else 4*record['original_median_ms']/1000
        try:raw=env.profile_json(cur,sql,deadline)
        except Exception as error:
            if type(error).__name__!='InterruptException':raise
            record[label+'_profile_status']='timeout'
            record['reason']=label+' profiler exceeded its execution guard; paired timings retained'
            continue
        record[label+'_profile_status']='ok'
        save(output/(label+'-profile.json'),raw)
        record[label+'_duckdb_metrics']={k:raw.get(k) for k in ['latency','cpu_time','system_peak_buffer_memory','system_peak_temp_dir_size','total_bytes_read','total_bytes_written','cumulative_rows_scanned']}
    return record


def training_diagnostics(run, steps):
    receipt=json.loads((run/'grpo_training.json').read_text())
    completions=read_jsonl(run/'completion_log.jsonl')[:steps*4*receipt['num_generations']]
    # Every optimizer update consumes four prompts. TRL may invoke the reward in
    # differently sized batches; task IDs, not offsets within a batch, define groups.
    groups=defaultdict(list)
    for row in completions:
        groups[(row.get('reward_call'),row['task_id'])].append(row)
    order=list(groups)[:steps*4]
    chosen=[r for task in order for r in groups[task]]
    varied=sum(len({r['reward'] for r in groups[task]})>1 for task in order)
    progress=[r for r in read_jsonl(run/'training_steps.jsonl') if r['step']<=steps]
    return {'training_prompts':len(order),'unique_training_queries':len({r['task_id'] for r in chosen}),'completions':len(chosen),
        'optimizer_steps':steps,'generations':receipt['num_generations'],'vllm_rollouts':receipt['vllm_rollouts'],
        'training_seconds_at_update':progress[-1]['training_elapsed_seconds'] if progress else None,
        'initial_adapter_sha256':receipt['initial_adapter_sha256'],
        'groups_with_reward_variation':varied,'group_variation_fraction':varied/len(order) if order else None,
        'positive_reward_candidates':sum(r['reward']>0 for r in chosen),
        'outcomes':dict(Counter(r['outcome'] for r in chosen))}


def main():
    global VERSION,ARMS,EVALUATIONS
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory',type=Path,required=True)
    parser.add_argument('--aws200',action='store_true')
    args=parser.parse_args();directory=args.directory.resolve()
    if args.aws200:
        from grpo_aws200 import VERSION,ARMS,EVALUATIONS
    manifest,train,validation=load_frozen(directory/'inputs')
    status=json.loads((directory/'status.json').read_text())
    if status['status']!='generation_complete':raise ValueError('GPU generation/training is incomplete')
    cache=BASE/'results/grpo-aws200-v1/payload/run/dbs' if args.aws200 else BASE/'results/grpo-small-v1-cpu-dbs'
    sets={kind:db.build_tpc(str(cache/kind),kind) for kind in ['tpch','tpcds']}
    env.configure(threads=2,memory_limit='4GB',verify_timeout_s=None,orig_timeout_s=60)
    result_root=directory/'cpu-validation';result_root.mkdir(exist_ok=True)
    base_times={}
    for row in validation:
        cur=env._db(sets[row['schema']]['timing']).cursor()
        env._run(cur,row['sql'],60)
        base_times[row['query_index']]=statistics.median(env._run(cur,row['sql'],60)[1]*1000 for _ in range(5))
    all_rows=[]; summaries={}
    def grade(row,response,path):
        if response['input_sha256']!=row['input_sha256']:raise ValueError('Generation input checksum differs')
        if response['status']!='generated':return {'status':'invalid_generation','equivalence_status':'not_verified','reason':response.get('error','')}
        if digest(response['candidate_sql'])!=response['candidate_sha256']:raise ValueError('Stored candidate changed')
        if (path/'result.json').exists():return json.loads((path/'result.json').read_text())
        try:result=check(row,response['candidate_sql'],sets[row['schema']],path)
        except Exception as error:result={'status':'error','equivalence_status':'not_verified','reason':f'{type(error).__name__}: {error}'}
        save(path/'result.json',result);return result
    for evaluation in EVALUATIONS:
        identifier=evaluation['id'];responses=read_jsonl(directory/'evaluations'/identifier/'responses.jsonl')
        by_index={r['query_index']:r for r in responses}
        generation=json.loads((directory/'evaluations'/identifier/'generation_complete.json').read_text())
        if generation['model'] != MODEL or generation['revision'] != REVISION or generation['input_mode'] != evaluation['input_mode']:
            raise ValueError('Validation experiment configuration differs')
        if bool(evaluation['adapter']) != bool(generation['adapter_sha256']):
            raise ValueError('Validation adapter identity differs')
        if generation['validation_prompts_sha256'] != checksum(directory/'evaluations'/identifier/'prompts.jsonl'):
            raise ValueError('Validation prompts changed')
        prompt_rows={r['query_index']: r for r in read_jsonl(directory/'evaluations'/identifier/'prompts.jsonl')}
        for r in responses:
            if r['prompt_sha256'] != digest(json.dumps(prompt_rows[r['query_index']]['messages'],sort_keys=True)):
                raise ValueError('Model prompt checksum differs')
            expected={k:v for k,v in generation.items() if k not in ('queries','status')}
            if r['provenance'] != expected: raise ValueError('Validation model/adapter provenance differs')
        if len(responses)!=32 or set(by_index)!={r['query_index'] for r in validation}:
            raise ValueError('Validation responses are incomplete or duplicated')
        rows=[]
        for source in validation:
            result=grade(source,by_index[source['query_index']],result_root/identifier/str(source['query_index']))
            record={'arm':identifier,'query_index':source['query_index'],'schema':source['schema'],**result}
            rows.append(record);all_rows.append(record)
            save(result_root/'progress.json',{'arm':identifier,'checked':len(rows),'total_per_arm':32})
        good=[r for r in rows if r['status']=='ok']
        effective={r['query_index']:r['speedup'] if r.get('plan_changed') else 1.0 for r in good}
        ratios=[effective.get(r['query_index'],1.0) for r in validation]
        original=sum(base_times.values())
        deployed=sum(base_times[r['query_index']]/effective.get(r['query_index'],1.0) for r in validation)
        summary={'queries':32,'statuses':dict(Counter(r['status'] for r in rows)),
            'equivalence_statuses':dict(Counter(r['equivalence_status'] for r in rows)),
            'copies_by_ast':sum(r.get('trivial_ast',False) for r in good),
            'same_plan_equivalent':sum(not r.get('plan_changed',False) for r in good),
            'plan_changed_equivalent':sum(r.get('plan_changed',False) for r in good),
            'equivalent_speedup_over_1_1':sum(r.get('plan_changed',False) and r['speedup']>1.1 for r in good),
            'equivalent_slowdown_below_1_over_1_1':sum(r.get('plan_changed',False) and r['speedup']<1/1.1 for r in good),
            'copy_plan_neutral_fallback_geometric_mean':math.exp(statistics.mean(math.log(v) for v in ratios)),
            'copy_plan_neutral_fallback_total_ratio':original/deployed,
            'scope':'All 32 validation cases; measured paired ratios for equivalent changed plans, 1x original fallback otherwise. Calculated fallback policy excludes generation/verification overhead.'}
        if evaluation['adapter']:
            arm=evaluation['adapter'].split('/')[0]
            middle=re.search(r'/step(\d+)-adapter$',evaluation['adapter'])
            steps=int(middle[1]) if middle else next(a['steps'] for a in ARMS if a['id']==arm)
            summary['training']=training_diagnostics(directory/'arms'/arm,steps)
        summaries[identifier]=summary
    # Headroom uses only the first 16 frozen TRAIN queries, never validation/test.
    sources={r['query_index']:r for r in train[:16]}
    head=read_jsonl(directory/'evaluations/base-explain/headroom.jsonl')
    if len(head)!=128 or len({(r['query_index'],r['draw']) for r in head})!=128:
        raise ValueError('Headroom candidates incomplete or duplicated')
    head_prompts={r['query_index']:r for r in read_jsonl(directory/'evaluations/base-explain/headroom-prompts.jsonl')}
    for r in head:
        if r['query_index'] not in sources or not 0<=r['draw']<8:
            raise ValueError('Headroom leaks beyond training subset')
        if r['provenance']['adapter_sha256'] is not None or r['provenance']['model'] != MODEL or r['provenance']['revision'] != REVISION:
            raise ValueError('Headroom model provenance differs')
        if r['prompt_sha256'] != digest(json.dumps(head_prompts[r['query_index']]['messages'],sort_keys=True)):
            raise ValueError('Headroom prompt checksum differs')
    possible=defaultdict(list)
    for response in head:
        source=sources[response['query_index']]
        result=grade(source,response,result_root/'headroom'/str(source['query_index'])/str(response['draw']))
        all_rows.append({'arm':'headroom','query_index':source['query_index'],'draw':response['draw'],'schema':source['schema'],**result})
        if result['status']=='ok' and result.get('plan_changed'):possible[source['query_index']].append(result['speedup'])
    final={'version':VERSION,'status':'complete','test_queries_used':0,'validation_queries':32,
        'train_queries_short':200 if args.aws200 else 20,'train_queries_long':len(train),'arms':summaries,
        'training_only_headroom':{'queries':16,'candidates_each':8,'queries_with_verified_speedup_over_1_1':sum(max(possible.get(i,[0]))>1.1 for i in sources)},
        'limitations':'Single seed and tiny validation sample; diagnostic, not statistical significance or test performance.',
        'gpu_run':status,'input_manifest_sha256':checksum(directory/'inputs/manifest.json')}
    save(directory/'small_experiments.summary.json',final)
    fields=['arm','query_index','draw','schema','status','equivalence_status','equivalence_method','reason','trivial_ast','plan_changed','original_median_ms','rewrite_median_ms','speedup','rewrite_timeout_factor','samples_ms','original_profile_status','rewrite_profile_status','original_duckdb_metrics','rewrite_duckdb_metrics','paired_process_cpu_seconds','paired_process_cpu_utilization_percent','paired_process_disk_read_bytes','paired_process_disk_write_bytes']
    with (directory/'small_experiments.csv').open('w',newline='') as target:
        writer=csv.DictWriter(target,fieldnames=fields);writer.writeheader()
        for row in all_rows:
            writer.writerow({k:json.dumps(row[k]) if isinstance(row.get(k),(dict,list)) else row.get(k,'') for k in fields})
    print(json.dumps(final,indent=2))


if __name__=='__main__':main()
