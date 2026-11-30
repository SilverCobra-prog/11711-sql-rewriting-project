# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3", "tokenizers"]
# ///
"""Freeze 200 balanced training queries for the four-GPU AWS GRPO pilots."""
from collections import Counter
import json
import statistics
import sys
from pathlib import Path
from tokenizers import Tokenizer
import duckdb

from grpo_common import BASE,ROOT,checksum,digest,read_jsonl,held_out_signatures,assert_no_held_out_overlap,MODEL,REVISION
from grpo_small_common import save,sha
from prepare_grpo_small import run

VERSION='grpo-aws200-v1'


def main():
    target=BASE/'grpo/aws200-v1'
    if (target/'manifest.json').exists():raise ValueError('Already frozen; do not resample')
    source=BASE/'grpo/v1';meta=json.loads((source/'manifest.json').read_text())
    if checksum(source/'train_tasks.jsonl')!=meta['tasks_sha256']:raise ValueError('Training pool changed')
    splits=json.loads((BASE/'splits/v1/summary.json').read_text())
    for name in ['train.jsonl','validation.jsonl','test.jsonl']:
        if checksum(BASE/'splits/v1'/name)!=splits['manifest_sha256'][name]:raise ValueError('Frozen split changed')
    full_train={r['query_index']:r for r in read_jsonl(BASE/'splits/v1/train.jsonl')}
    validation=read_jsonl(BASE/'grpo/small-v1/validation.jsonl')
    held=read_jsonl(BASE/'splits/v1/validation.jsonl')+read_jsonl(BASE/'splits/v1/test.jsonl')
    paths=BASE/'results/grpo-small-v1-cpu-dbs'
    cons={k:duckdb.connect(str(paths/k/f'{k}-dev.duckdb'),read_only=True) for k in ['tpch','tpcds']}
    timing={k:duckdb.connect(str(paths/k/f'{k}-timing.duckdb'),read_only=True) for k in cons}
    for c in [*cons.values(),*timing.values()]:c.execute("SET threads=2; SET memory_limit='4GB'")
    kept={k:[] for k in cons};reject=Counter()
    for row in sorted(read_jsonl(source/'train_tasks.jsonl'),key=lambda r:sha(VERSION+':'+str(r['query_index']))):
        kind=row['schema']
        if len(kept[kind])==100:continue
        original=full_train[row['query_index']]
        if original['split']!='train' or original['input_sha256']!=row['input_sha256'] or digest(row['sql'])!=row['input_sha256']:
            raise ValueError('Training provenance differs')
        try:
            a,n,_=run(cons[kind],row['sql'],1)
            b,_,_=run(cons[kind],row['sql'],1)
            if not n or a!=b:reject['empty_unstable']+=1;continue
            tt=statistics.median(run(timing[kind],row['sql'],2)[2] for _ in range(3))
            if not .01<=tt<=1:reject['outside_10ms_1s_band']+=1;continue
        except Exception as error:reject[type(error).__name__]+=1;continue
        kept[kind].append({**row,'split':'train','dev_rows':n,'selection_timing_seconds':tt})
        print(kind,len(kept[kind]),'/100',row['query_index'],flush=True)
        if all(len(v)==100 for v in kept.values()):break
    if any(len(v)!=100 for v in kept.values()):raise ValueError('Insufficient eligible queries: '+str({k:len(v) for k,v in kept.items()}))
    rows=[r for pair in zip(kept['tpch'],kept['tpcds']) for r in pair]
    assert_no_held_out_overlap(rows,held_out_signatures(held),'all validation and test')
    assert_no_held_out_overlap(validation,held_out_signatures(list(full_train.values())+read_jsonl(BASE/'splits/v1/test.jsonl')),'all train and test')
    target.mkdir(parents=True,exist_ok=True)
    for name,data in [('train.jsonl',rows),('validation.jsonl',validation)]:
        (target/name).write_text(''.join(json.dumps(r)+'\n' for r in data))
    save(target/'train_manifest.json',{'tasks':200,'tasks_sha256':checksum(target/'train.jsonl')})
    save(target/'manifest.json',{'version':VERSION,'model':MODEL,'revision':REVISION,
        'train_queries':200,'validation_queries':32,'training_by_schema':{k:len(v) for k,v in kept.items()},
        'source_train_pool_sha256':meta['tasks_sha256'],'source_split_sha256':splits['manifest_sha256'],
        'selection':'Deterministic balanced sample from existing training-only eligible pool; stable nonempty dev outputs <=10000 rows; median of three timing runs 10ms-1s on SF0.1; no model outputs used',
        'selection_rejections':dict(reject),'test_use':'Disjointness signatures only',
        'files':{n:checksum(target/n) for n in ['train.jsonl','validation.jsonl','train_manifest.json']}})


if __name__=='__main__':main()
