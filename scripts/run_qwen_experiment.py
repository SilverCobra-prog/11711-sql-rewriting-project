"""Run local Qwen generation, isolated DuckDB timing, output verification, and final push."""
import argparse
from datetime import datetime,timezone
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'benchmarks'
RUN=BASE/'results/qwen3_8-27b-pass1'


def command(*arguments):
    subprocess.run(list(map(str,arguments)),cwd=ROOT,check=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-push',action='store_true')
    args=parser.parse_args();RUN.mkdir(parents=True,exist_ok=True)
    def status(phase,**extra):
        path=BASE/'qwen3_8_27b.status.json'
        record=json.loads(path.read_text()) if path.exists() else {}
        record.update(status=phase,phase=phase,updated_utc=datetime.now(timezone.utc).isoformat(),**extra)
        temporary=path.with_suffix('.json.part');temporary.write_text(json.dumps(record,indent=2)+'\n');temporary.replace(path)
        (RUN/'experiment_progress.json').write_text(json.dumps(record,indent=2)+'\n')
    with (RUN/'experiment.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('A Qwen experiment is already running')
        try:
            status('generating')
            command('uv','run','--python','3.13','scripts/qwen_local_rewrite_pass.py','generate')
            status('waiting_for_existing_sql_worker',model_unloaded_before_benchmark=True)
            previous=BASE/'ministral_14b_equivalence.summary.json'
            while not previous.exists() or json.loads(previous.read_text()).get('status')!='complete':time.sleep(30)
            # Generation ran in a child process which has exited; no MLX weights remain loaded here.
            benchmark=BASE/'results/qwen3_8-27b-benchmark';output=BASE/'qwen3_8_27b.csv'
            status('benchmarking',benchmark_workers=1,regression_limit_factor=4)
            benchmark_args=['uv','run','scripts/benchmark_blind_rewrites.py','--rewrite-run',RUN,
                '--work-dir',benchmark,'--output',output]
            if (benchmark/'run.json').exists():benchmark_args.append('--resume')
            command(*benchmark_args)
            gate=RUN/'benchmark_complete.json';gate.write_text(json.dumps({'phase':'complete'})+'\n')
            status('checking_equivalence')
            command('uv','run','scripts/verify_rewrite_results.py','--input',output,'--wait-for',gate,
                '--work-dir',BASE/'results/qwen3_8-27b-equivalence','--output',BASE/'qwen3_8_27b_equivalence.csv')
            status('summarizing')
            command(sys.executable,'scripts/summarize_rewrite_timings.py','--input',output,
                '--output',BASE/'qwen3_8_27b_timing_comparison.csv')
            status('complete')
            if not args.no_push:
                artifacts=[f'benchmarks/{name}' for name in ('qwen3_8_27b.status.json',
                    'qwen3_8_27b.csv','qwen3_8_27b.summary.json',
                    'qwen3_8_27b_equivalence.csv','qwen3_8_27b_equivalence.summary.json',
                    'qwen3_8_27b_timing_comparison.csv','qwen3_8_27b_timing_comparison.summary.json')]
                def git(*options):return subprocess.check_output(['git',*options],cwd=ROOT,text=True).strip()
                if git('branch','--show-current')!='main':raise ValueError('Branch changed; final push needs review')
                if git('remote','get-url','origin').removesuffix('.git')!='https://github.com/SilverCobra-prog/11711-sql-rewriting-project':
                    raise ValueError('Remote changed; final push needs review')
                if set(git('diff','--cached','--name-only').splitlines())-set(artifacts):
                    raise ValueError('Unrelated staged changes; not committing them')
                command('git','add','--',*artifacts);command('git','diff','--cached','--check')
                if git('diff','--cached','--name-only'):
                    command('git','commit','-m','Record local Qwen 27B timings and output-equivalence results')
                command('git','push','origin','main')
                commit=git('rev-parse','HEAD')
                if git('ls-remote','origin','refs/heads/main').split()[0]!=commit:raise ValueError('Final Qwen remote commit differs')
                (RUN/'published.json').write_text(json.dumps({'commit':commit,'published_utc':datetime.now(timezone.utc).isoformat()})+'\n')
        except Exception as error:
            status('needs_attention',error=str(error));raise
    return 0


if __name__=='__main__':raise SystemExit(main())
