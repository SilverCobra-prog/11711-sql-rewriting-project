#!/usr/bin/env python3
"""Export checkpointed coverage observations for the selected 409-case error retest.

Run from the repository root: python3 scripts/report_error_retest.py
"""
import csv,json,hashlib,sys
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
csv.field_size_limit(sys.maxsize)
BASE=Path.cwd()/'benchmarks';target=BASE/'error_retest_409.csv'
indices=json.loads((BASE/'error_retest_409.indices.json').read_text());wanted=set(indices)
with (BASE/'execution_results.csv').open(newline='') as f:
 reader=csv.DictReader(f);fields=reader.fieldnames+['compatibility_notes','previous_status','previous_error','observation_source'];baseline={int(r['query_index']):r for r in reader if int(r['query_index']) in wanted}
assert len(baseline)==409 and all(r['status']=='error' for r in baseline.values())
observations={};runs=[];duplicates=[]
for name in ('error-retest-409','error-retest-409-tail'):
 directory=BASE/'results'/name
 if not directory.exists():continue
 runs.append({'work_dir':str(directory.relative_to(BASE.parent)),**json.loads((directory/'run.json').read_text())})
 for line in (directory/'checkpoint.jsonl').read_text().splitlines():
  r=json.loads(line);index=r['query_index'];assert index in wanted
  previous=baseline[index]
  for field in ('dataset','query_id','role','source_path','source_sha256','source_sql'):assert str(r[field])==previous[field],(index,field)
  assert r['executed_sha256']==hashlib.sha256(r['executed_sql'].encode()).hexdigest(),index
  r['observation_source']=name
  if index in observations:duplicates.append({'query_index':index,'preferred_status':observations[index]['status'],'additional_status':r['status']})
  else:observations[index]=r
rows=[]
for index in indices:
 previous=baseline[index]
 if index in observations:r=dict(observations[index])
 else:
  r={k:previous[k] for k in ('query_index','dataset','query_id','role','schema','source_path','source_sha256','source_sql','executed_path','database')}
  r['status']='pending'
 r.update(previous_status=previous['status'],previous_error=previous['error']);rows.append(r)
with target.with_suffix('.csv.part').open('w',newline='',encoding='utf-8') as f:
 w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
target.with_suffix('.csv.part').replace(target)
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
now=datetime.now(timezone.utc).isoformat();status=dict(Counter(r['status'] for r in rows))
summary={'queries':409,'completed':len(observations),'status':status,'by_dataset':{d:dict(Counter(r['status'] for r in rows if r['dataset']==d)) for d in sorted({r['dataset'] for r in rows})},'csv':'benchmarks/error_retest_409.csv','csv_sha256':sha(target),'baseline_csv_sha256':sha(BASE/'execution_results.csv'),'selection_sha256':sha(BASE/'error_retest_409.indices.json')}
metadata={'complete':len(observations)==409,'updated_utc':now,'started_utc':min(r['started_utc'] for r in runs),'duckdb_version':'1.4.3','workers_max':len(runs),'warmup':0,'repeats':1,'note':'Coverage retest; independent serial workers may overlap. Main-run observations take precedence on duplicates. Pending rows contain no reused measurements. Retest selection predates MusicBrainz exclusion; selected indices are unchanged. Historical CSV is preserved.','runs':runs,'duplicate_observations':duplicates}
if metadata['complete']:metadata['finished_utc']=now
for suffix,obj in [('.summary.json',summary),('.run.json',metadata)]:target.with_suffix(suffix).write_text(json.dumps(obj,indent=2)+'\n')
print(json.dumps(summary,indent=2))
