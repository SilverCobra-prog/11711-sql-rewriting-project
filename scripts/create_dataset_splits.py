# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Build frozen source-level train/validation/ID/OOD splits without changing running catalogs."""
import argparse
from collections import Counter,defaultdict
import hashlib
import json
from pathlib import Path
import re
import urllib.request

import index_benchmarks as index
from execute_all_queries import BASE,ROOT,DATABASES,setup_for
from blind_rewrite_pass import read_jsonl

SEED='sql-rewriting-split-v1-2026-11-21'
TARGETS={'sqlstorm':{'train':4000,'validation':500,'id_test':500},
         'duckdb':{'train':400,'validation':50,'id_test':50}}
OOD={'tpch':22,'tpcds':99,'dsb':37,'job':113,'effi_sql':300}
TOKEN=re.compile(r"--[^\r\n]*|/\*[\s\S]*?\*/|'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|[A-Za-z_][A-Za-z_0-9$]*|[^\s]",re.S)


def sha(value):return hashlib.sha256(value.encode() if isinstance(value,str) else value).hexdigest()


def group_id(sql):
    tokens=[]
    for match in TOKEN.finditer(sql):
        token=match.group()
        if token.startswith('--') or token.startswith('/*'):continue
        if token.startswith("'"):token='<string>'
        elif re.fullmatch(r'(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?',token):token='<number>'
        elif not token.startswith('"'):token=token.lower()
        tokens.append(token)
    return sha(json.dumps(tokens,separators=(',',':')))


def get_json(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'sql-rewriting-split-builder/1.0'}),timeout=60) as response:
        return json.load(response)


def subset(groups,target):
    """Exact-size subset of whole query families, ordered by a deterministic seeded hash."""
    ordered=sorted(groups,key=lambda key:sha(SEED+':'+key));parents={0:None}
    for key in ordered:
        weight=len(groups[key])
        for total in sorted(list(parents),reverse=True):
            nxt=total+weight
            if nxt<=target and nxt not in parents:parents[nxt]=(total,key)
        if target in parents:break
    if target not in parents:raise ValueError(f'Cannot allocate {target} records without splitting query families')
    selected=set();total=target
    while total:
        total,key=parents[total];selected.add(key)
    return selected


def partition(rows,targets):
    groups=defaultdict(list)
    for row in rows:groups[row['leakage_group']].append(row)
    output={}
    for split in ('id_test','validation'):
        chosen=subset(groups,targets[split]);output[split]=[r for key in chosen for r in groups.pop(key)]
    output['train']=[r for family in groups.values() for r in family]
    if len(output['train'])!=targets['train']:raise ValueError('Training count differs')
    return output


def build(directory,fetch):
    relative=str(directory.relative_to(BASE))
    catalog=read_jsonl(BASE/'catalog.jsonl');catalog_by_index={r['query_index']:r for r in catalog}
    parent=BASE/'results/ministral-14b-blind-pass1'
    prepared=json.loads((parent/'prepare.json').read_text())
    for name in ('inputs.jsonl','requests.jsonl'):
        if sha((parent/name).read_bytes())!=prepared[name+'_sha256']:raise ValueError('Initial manifests changed')
    requests={r['request_key']:r for r in read_jsonl(parent/'requests.jsonl')}
    tasks={};rows=[];replacements=[]
    lock=index.LOCK;source_map=lock['sources'];source_files={r['path']:r for r in lock['files']}
    def portable(task):
        task=dict(task);task.pop('source_sql',None);task.pop('sql',None)
        if task['database']!=':memory:':task['database']=str(Path(task['database']).relative_to(BASE))
        return task
    def record(item,sql,task,supplemental=False):
        if sha((BASE/item['path']).read_bytes())!=item['sha256']:raise ValueError('Source changed: '+item['path'])
        row={'query_index':item['query_index'],'dataset':item['dataset'],'query_id':item['id'],
            'role':'original','kind':item.get('kind','query'),'schema':item['schema'],
            'source_path':item['path'],'source_sha256':item['sha256'],'source_url':item['source_url'],
            'source_revision':source_map[item['dataset']]['revision'],
            'sql':sql,'input_sha256':sha(sql),'leakage_group':group_id(sql),
            'supplemental':supplemental}
        if item.get('reference_path'):
            row.update(reference_path=item['reference_path'],reference_sha256=item['reference_sha256'])
        tasks[item['query_index']]=portable(task)
        return row
    for entry in read_jsonl(parent/'inputs.jsonl'):
        if entry['role']!='original':continue
        item=catalog_by_index[entry['query_index']]
        rows.append(record(item,requests[entry['request_key']]['input_sql'],entry['task']))
    ood_rows=[r for r in rows if r['dataset'] in OOD]
    ood_groups={r['leakage_group'] for r in ood_rows}
    dropped=[r for r in rows if r['dataset'] in TARGETS and r['leakage_group'] in ood_groups]
    eligible=[r for r in rows if r['dataset'] in TARGETS and r['leakage_group'] not in ood_groups]
    # Add source-only cases in a split-specific catalog; global indices/catalogs stay unchanged.
    excluded=read_jsonl(BASE/'catalog.excluded.jsonl')
    reserved=[r.get('reference_query_index',r['query_index']) for r in catalog+excluded]
    next_index=max(reserved)+1
    def new_item(dataset,identifier,path,sql,schema,source_url,source_path):
        nonlocal next_index
        target=BASE/path;target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists() and target.read_text()!=sql:raise ValueError('Supplemental source changed')
        target.write_text(sql)
        item={'query_index':next_index,'dataset':dataset,'id':identifier,'path':path,'sha256':sha(target.read_bytes()),
              'schema':schema,'source_url':source_url,'source_path':source_path}
        next_index+=1
        if dataset=='duckdb':
            if identifier.split('/')[0] in ('imdb','imdb_plan_cost'):
                database=DATABASES['job'];mode='shared_job_database';plan=None
            else:
                database=None;mode='isolated_fixture_setup_tpch_tpcds_sf0.01';plan=setup_for({'definition':source_path})
        else:database=DATABASES[schema];mode='native_database';plan=None
        task={'query_index':item['query_index'],'dataset':dataset,'query_id':identifier,'schema':schema,
              'role':'original','source_path':path,'executed_path':path,'source_sha256':item['sha256'],
              'database':str(database) if database else ':memory:','setup_mode':mode,'plan':plan}
        row=record(item,sql,task,True);replacements.append(row);return row
    storm=[r for r in eligible if r['dataset']=='sqlstorm'];storm_groups={r['leakage_group'] for r in storm}
    selected_sources={r['source_path'] for r in lock['files'] if r['dataset']=='sqlstorm' and r['kind']=='query'}
    storm_revision=source_map['sqlstorm']['revision']
    for schema in ('job','stackoverflow','tpch','tpcds'):
        needed=1250-sum(r['schema']==schema for r in storm)
        if not needed:continue
        cache=directory/'source_trees'/f'sqlstorm-{schema}.json'
        if cache.exists():tree=json.loads(cache.read_text())
        else:
            if not fetch:raise ValueError('Missing replacement source listing; rerun with --fetch-replacements')
            contents=get_json(f'https://api.github.com/repos/SQL-Storm/SQLStorm/contents/v1.0/{schema}?ref={storm_revision}')
            query_dir=next(r for r in contents if r['name']=='queries')
            tree=get_json('https://api.github.com/repos/SQL-Storm/SQLStorm/git/trees/'+query_dir['sha'])
            if tree.get('truncated'):raise ValueError('Replacement source tree is truncated')
            cache.parent.mkdir(parents=True,exist_ok=True);cache.write_text(json.dumps(tree,indent=2)+'\n')
        for candidate in sorted(tree['tree'],key=lambda r:sha(f'v1.0/{schema}/queries/'+r['path'])):
            source_path=f'v1.0/{schema}/queries/'+candidate['path']
            if source_path in selected_sources or not source_path.endswith('.sql'):continue
            path=f'{relative}/sources/sqlstorm/{source_path}'
            url=f'https://raw.githubusercontent.com/SQL-Storm/SQLStorm/{storm_revision}/{source_path}'
            target=BASE/path
            if target.exists():data=target.read_bytes()
            else:
                if not fetch:raise ValueError('Missing supplemental SQL; rerun with --fetch-replacements')
                with urllib.request.urlopen(url,timeout=60) as response:data=response.read()
            if hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()!=candidate['sha']:
                raise ValueError('Supplemental Git blob checksum differs')
            sql=data.decode()
            if group_id(sql) in ood_groups or group_id(sql) in storm_groups:continue
            new=new_item('sqlstorm',source_path[:-4],path,sql,schema,url,source_path)
            new['upstream_git_blob_sha1']=candidate['sha'];storm.append(new);storm_groups.add(new['leakage_group'])
            needed-=1
            if not needed:break
        if needed:raise ValueError(f'Not enough nonoverlapping SQLStorm sources for {schema}')
    duck=[r for r in eligible if r['dataset']=='duckdb' and r['leakage_group'] not in storm_groups]
    existing={r['query_id'] for r in rows if r['dataset']=='duckdb'}
    for source in sorted([r for r in lock['files'] if r['dataset']=='duckdb' and r['kind']=='definition'],key=lambda r:sha(r['source_path'])):
        if len(duck)>=500:break
        identifier=str(Path(source['source_path']).relative_to('benchmark').with_suffix(''))
        if identifier in existing:continue
        sql,reason=index.duckdb_query(source)
        if reason or not sql or not re.match(r'(SELECT|WITH|FROM|SUMMARIZE|EXPLAIN|PIVOT)\b',re.sub(r'/\*.*?\*/|--[^\n]*','',sql,flags=re.S).lstrip(),re.I):continue
        sql=sql.rstrip()+'\n';family=group_id(sql)
        if family in ood_groups or family in storm_groups:continue
        try:setup_for({'definition':source['source_path']})
        except Exception:continue
        path=f'{relative}/sources/duckdb/{identifier}.sql'
        duck.append(new_item('duckdb',identifier,path,sql,'duckdb_benchmark',source['url'],source['source_path']))
    if len(duck)!=500 or len(storm)!=5000:raise ValueError('Eligible corpus does not meet requested totals')
    partitions={name:[] for name in ('train','validation','id_test','ood_test')}
    partitions['ood_test']=ood_rows
    for dataset,records in [('sqlstorm',storm),('duckdb',duck)]:
        for split,chosen in partition(records,TARGETS[dataset]).items():partitions[split].extend(chosen)
    memberships={}
    for split,records in partitions.items():
        for row in records:
            previous=memberships.setdefault(row['leakage_group'],split)
            if previous!=split:raise ValueError('Cross-split structural leakage')
            row['split']=split
        partitions[split]=sorted(records,key=lambda r:r['query_index'])
    directory.mkdir(parents=True,exist_ok=True)
    def write(name,records):
        (directory/name).write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in records))
    for name,records in partitions.items():
        write(name+'.jsonl',records)
        (directory/(name+'.indices.json')).write_text(json.dumps([r['query_index'] for r in records],indent=2)+'\n')
    tests=sorted(partitions['id_test']+partitions['ood_test'],key=lambda r:r['query_index'])
    write('test.jsonl',tests);(directory/'test.indices.json').write_text(json.dumps([r['query_index'] for r in tests],indent=2)+'\n')
    selected=[r for records in partitions.values() for r in records];selected_ids={r['query_index'] for r in selected}
    write('execution_tasks.jsonl',[tasks[i] for i in sorted(selected_ids)])
    write('replaced_for_overlap.jsonl',[{k:v for k,v in row.items() if k!='sql'} for row in dropped])
    summary={'version':'v1','seed':SEED,'total_queries':len(selected),'test_queries':len(tests),
        'counts':{split:dict(Counter(r['dataset'] for r in records)) for split,records in partitions.items()},
        'totals':{split:len(records) for split,records in partitions.items()},
        'source_catalog_sha256':sha((BASE/'catalog.jsonl').read_bytes()),'source_lock_sha256':sha((BASE/'sources.lock.json').read_bytes()),
        'excluded_indices':[1683,3571],'musicbrainz_included':False,'effi_sql_reference_examples_in_prompt':False,
        'ood_scope':'Held-out benchmark sources; schemas overlap SQLStorm and other datasets.',
        'grouping':'SQL tokens with comments/whitespace removed, unquoted identifiers folded to lowercase, numeric/string literals normalized; whole families stay together.',
        'supplemental_counts':dict(Counter(r['dataset'] for r in replacements)),
        'supplemental_indices':[r['query_index'] for r in replacements],
        'overlap_replacements':dict(Counter(r['dataset'] for r in dropped)),
        'group_leakage_count':0,'runner_sha256':sha(Path(__file__).read_bytes())}
    summary['manifest_sha256']={name:sha((directory/name).read_bytes()) for name in sorted(p.name for p in directory.glob('*.jsonl'))}
    (directory/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps(summary,indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=BASE/'splits/v1')
    parser.add_argument('--fetch-replacements',action='store_true')
    args=parser.parse_args();build(args.output.resolve(),args.fetch_replacements)


if __name__=='__main__':main()
