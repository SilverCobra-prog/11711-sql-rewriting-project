# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Annotate the combined benchmark CSV with output equivalence; never alter SQL."""
import argparse
from collections import Counter
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import signal
import threading
import time

from benchmark_duckdb import BASE,checksum
from benchmark_blind_rewrites import run_attempt,regression_limit_ms
from blind_rewrite_pass import read_jsonl,digest
from query_diagnostics import save


def exact_query_identity(row):
    """Semantic identity proof for successfully executed, byte-identical SQL.

    Remove only outer whitespace. Do not normalize literals, case, comments,
    aliases or plans. This is not a claim that two nondeterministic executions
    would produce identical samples.
    """
    if (row.get('generation_status') == 'generated' and row.get('baseline_status') == 'ok'
            and row.get('rewritten_status') == 'ok' and row.get('input_sql', '').strip()
            and row['input_sql'].strip() == row.get('rewritten_sql', '').strip()):
        return {'equivalence_status': 'equivalent',
                'equivalence_reason': 'Original and rewrite are byte-identical SQL after outer whitespace removal',
                'equivalence_scope': 'identical_sql_semantics',
                'equivalence_method': 'byte_identical_sql_ignoring_outer_whitespace'}
    return None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,default=BASE/'ministral_14b_combined.csv')
    parser.add_argument('--wait-for',type=Path,default=BASE/'results/ministral-14b-retry1/retry-progress.json')
    parser.add_argument('--work-dir',type=Path,default=BASE/'results/ministral-14b-equivalence')
    parser.add_argument('--output',type=Path,default=BASE/'ministral_14b_equivalence.csv')
    parser.add_argument('--tasks-from',type=Path,help='Optional frozen input manifest containing per-index execution tasks')
    parser.add_argument('--baseline',type=Path,default=BASE/'execution_profiled_fair.csv')
    parser.add_argument('--upgrade-runner',action='store_true',help='Archive prior scheduler metadata; comparison and worker hashes must still match')
    args=parser.parse_args();directory=args.work_dir.resolve();directory.mkdir(parents=True,exist_ok=True)
    stopping=threading.Event()
    signal.signal(signal.SIGINT,lambda *_:stopping.set());signal.signal(signal.SIGTERM,lambda *_:stopping.set())
    while not args.wait_for.exists() or json.loads(args.wait_for.read_text()).get('phase')!='complete':
        save(directory/'progress.json',{'status':'waiting_for_benchmarks','updated_utc':datetime.now(timezone.utc).isoformat()})
        if stopping.wait(10):return 130
    csv.field_size_limit(2**31-1)
    with args.input.open(newline='') as source:rows=list(csv.DictReader(source))
    manifest=digest(json.dumps([(r['query_index'],digest(r['input_sql']),digest(r['rewritten_sql']),
        r['rewritten_status'],r['baseline_status']) for r in rows],sort_keys=True))
    configuration={'queries':len(rows),'manifest_sha256':manifest,'runner_sha256':checksum(Path(__file__)),
        'comparator_sha256':checksum(Path(__file__).with_name('result_equivalence.py')),
        'worker_sha256':checksum(Path(__file__).with_name('execute_all_queries.py')),
        'case_timeout_seconds':300,'rewrite_execution_limit_factor':4,'scope':'loaded_test_data'}
    task_file=args.tasks_from or BASE/'results/ministral-14b-blind-pass1/inputs.jsonl'
    if args.tasks_from is not None:configuration['tasks_sha256']=checksum(task_file)
    if args.baseline.resolve()!=(BASE/'execution_profiled_fair.csv').resolve():configuration['baseline_sha256']=checksum(args.baseline)
    config_path=directory/'run.json'
    if config_path.exists():
        old=json.loads(config_path.read_text())
        changed={k for k in set(old)|set(configuration) if old.get(k)!=configuration.get(k)}
        if changed:
            if not args.upgrade_runner or changed!={'runner_sha256'}:raise ValueError('Verification resume differs')
            save(directory/'history'/f'runner-before-export-update-{time.time_ns()}.json',old)
    save(config_path,configuration)
    tasks={r['query_index']:r['task'] for r in read_jsonl(task_file)}
    with args.baseline.open(newline='') as source:baseline={int(r['query_index']):r for r in csv.DictReader(source)}
    journal=directory/'equivalence.jsonl';observed={}
    if journal.exists():observed={r['query_index']:r for r in read_jsonl(journal)}
    # Identity proofs cover every successful unchanged query, including previously
    # attempted comparisons. Keep earlier execution evidence in the journal/diagnostics.
    with journal.open('a') as identity_log:
        for row in rows:
            identity = exact_query_identity(row)
            index = int(row['query_index'])
            previous = observed.get(index, {})
            if identity and previous.get('equivalence_method') != identity['equivalence_method']:
                record = {**previous, 'query_index': index, **identity,
                          'equivalence_checked_utc': datetime.now(timezone.utc).isoformat()}
                if previous:
                    record['equivalence_previous_execution_status'] = previous.get('equivalence_status')
                    record['equivalence_previous_execution_reason'] = previous.get('equivalence_reason')
                identity_log.write(json.dumps(record) + '\n')
                observed[index] = record
    shared=directory/'databases';shared.mkdir(exist_ok=True);last_publish=0;current=None
    fields=['query_index','equivalence_status','equivalence_reason','equivalence_scope',
        'equivalence_method','equivalence_diagnostics_path','equivalence_checked_utc']

    def publish(status='running'):
        annotated=[];checks=[]
        for row in rows:
            record=observed.get(int(row['query_index']),{'query_index':int(row['query_index']),
                'equivalence_status':'not_verified','equivalence_reason':'Comparison pending',
                'equivalence_scope':'loaded_test_data'})
            annotated.append({**row,**{k:v for k,v in record.items() if k!='query_index'}})
            checks.append({k:record.get(k,'') for k in fields})
        for path,records,keys in [(args.input,annotated,list(dict.fromkeys(k for r in annotated for k in r))),
                                  (args.output,checks,fields)]:
            temporary=path.with_suffix('.csv.part')
            with temporary.open('w',newline='') as target:
                writer=csv.DictWriter(target,fieldnames=keys);writer.writeheader();writer.writerows(records)
            temporary.replace(path)
        summary_path=args.input.with_suffix('.summary.json')
        summary=json.loads(summary_path.read_text()) if summary_path.exists() else {}
        summary.update(csv_sha256=checksum(args.input),equivalence_verification_status=status,
            equivalence_checked=len(observed),equivalence_statuses=dict(Counter(r['equivalence_status'] for r in checks)),
            equivalence_updated_utc=datetime.now(timezone.utc).isoformat())
        save(summary_path,summary)
        save(directory/'progress.json',{'status':status,'queries':len(rows),'checked':len(observed),
            'outcomes':dict(Counter(r['equivalence_status'] for r in observed.values())),
            'running':current,'updated_utc':datetime.now(timezone.utc).isoformat()})
        save(args.output.with_suffix('.summary.json'),json.loads((directory/'progress.json').read_text()))

    publish()
    with journal.open('a') as output:
        for row in rows:
            if stopping.is_set():break
            index=int(row['query_index'])
            if index in observed:continue
            current=index
            result={'equivalence_status':'not_verified','equivalence_scope':'loaded_test_data'}
            if row['generation_status']!='generated':result['equivalence_reason']='No valid rewritten SQL'
            elif row['baseline_status']!='ok':result['equivalence_reason']='Original query did not complete successfully'
            elif row['rewritten_status']!='ok':result['equivalence_reason']='Rewritten query did not complete successfully: '+row['rewritten_status']
            else:
                task={**tasks[index],'sql':row['rewritten_sql'],
                    'executed_path':str(directory/'candidates'/f'{index:06d}.sql'),
                    'validation_original_sql':row['input_sql']}
                result,artifact=run_attempt(directory,shared,task,'equivalence',300,
                    execution_limit_ms=regression_limit_ms(baseline.get(index,{})))
                save(artifact/'equivalence.json',result)
                result={k:v for k,v in result.items() if k.startswith('equivalence_')}
                result.setdefault('equivalence_status','not_verified')
                result.setdefault('equivalence_reason','Comparison did not finish within its execution or case limit')
                result['equivalence_diagnostics_path']=str(artifact)
            record={'query_index':index,**result,'equivalence_checked_utc':datetime.now(timezone.utc).isoformat()}
            output.write(json.dumps(record)+'\n');output.flush();observed[index]=record;current=None
            if time.monotonic()-last_publish>10:publish();last_publish=time.monotonic()
            print(f'{index}: {record["equivalence_status"]}',flush=True)
    publish('stopped' if stopping.is_set() else 'complete')
    return 130 if stopping.is_set() else 0


if __name__=='__main__':raise SystemExit(main())
