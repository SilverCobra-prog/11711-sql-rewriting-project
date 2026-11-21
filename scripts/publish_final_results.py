"""Push final result artifacts once the output-comparison pass completes."""
import csv
from datetime import datetime,timezone
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'benchmarks'
ARTIFACTS=[f'benchmarks/{name}' for name in (
    'ministral_14b_blind_pass1.csv','ministral_14b_blind_pass1.summary.json',
    'ministral_14b_retry1.csv','ministral_14b_retry1.summary.json','ministral_14b_retry1.status.json',
    'ministral_14b_combined.csv','ministral_14b_combined.summary.json',
    'ministral_14b_equivalence.csv','ministral_14b_equivalence.summary.json',
    'ministral_14b_timing_comparison.csv','ministral_14b_timing_comparison.summary.json')]


def git(*arguments):
    result=subprocess.run(['git',*arguments],cwd=ROOT,text=True,capture_output=True)
    if result.returncode:raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def validate():
    csv.field_size_limit(2**31-1)
    with (BASE/'ministral_14b_combined.csv').open(newline='') as source:rows=list(csv.DictReader(source))
    if len(rows)!=6369 or len({r['query_index'] for r in rows})!=6369:raise ValueError('Incomplete or duplicate result indices')
    if any(None in row.values() or row['equivalence_reason']=='Comparison pending' for row in rows):
        raise ValueError('Unfinished output checks')
    manifest=hashlib.sha256(json.dumps([(r['query_index'],hashlib.sha256(r['input_sql'].encode()).hexdigest(),
        hashlib.sha256(r['rewritten_sql'].encode()).hexdigest(),r['rewritten_status'],r['baseline_status'])
        for r in rows],sort_keys=True).encode()).hexdigest()
    config=json.loads((BASE/'results/ministral-14b-equivalence/run.json').read_text())
    if manifest!=config['manifest_sha256']:raise ValueError('Verified SQL manifest changed')
    summary=json.loads((BASE/'ministral_14b_combined.summary.json').read_text())
    if hashlib.sha256((BASE/'ministral_14b_combined.csv').read_bytes()).hexdigest()!=summary['csv_sha256']:
        raise ValueError('Combined CSV checksum differs')
    with (BASE/'ministral_14b_equivalence.csv').open(newline='') as source:checks=list(csv.DictReader(source))
    if {r['query_index']:r['equivalence_status'] for r in checks}!={r['query_index']:r['equivalence_status'] for r in rows}:
        raise ValueError('Compact and combined verdicts differ')


def main():
    directory=BASE/'results/final-results-publish';directory.mkdir(parents=True,exist_ok=True)
    def status(state,**extra):
        path=directory/'status.json';temporary=path.with_suffix('.part')
        temporary.write_text(json.dumps({'status':state,'updated_utc':datetime.now(timezone.utc).isoformat(),**extra},indent=2)+'\n')
        temporary.replace(path)
    with (directory/'publisher.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return 0
        progress=BASE/'ministral_14b_equivalence.summary.json'
        while not progress.exists() or json.loads(progress.read_text()).get('status')!='complete':
            status('waiting_for_equivalence_completion');time.sleep(30)
        try:
            validate()
            subprocess.run([sys.executable,str(ROOT/'scripts/summarize_rewrite_timings.py')],cwd=ROOT,check=True)
            if git('branch','--show-current')!='main':raise ValueError('Current branch changed; final push needs review')
            remote=git('remote','get-url','origin')
            if remote.removesuffix('.git')!='https://github.com/SilverCobra-prog/11711-sql-rewriting-project':
                raise ValueError('Remote changed; final push needs review')
            staged=set(git('diff','--cached','--name-only').splitlines())
            if staged-set(ARTIFACTS):raise ValueError('Unrelated staged changes; not committing them')
            git('add','--',*ARTIFACTS)
            git('diff','--cached','--check')
            if git('diff','--cached','--name-only'):
                git('commit','-m','Record final rewrite benchmark outcomes and output equivalence')
            status('pushing',commit=git('rev-parse','HEAD'))
            git('push','origin','main')
            commit=git('rev-parse','HEAD')
            if git('ls-remote','origin','refs/heads/main').split()[0]!=commit:
                raise ValueError('Remote commit does not match final local commit')
            status('pushed',commit=commit)
            print('Final verified results pushed:',commit,flush=True)
        except Exception as error:
            status('needs_attention',error=str(error));raise
    return 0


if __name__=='__main__':raise SystemExit(main())
