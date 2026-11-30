"""Matched 200-query GRPO pilots, one independent arm per L4."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time

from grpo_common import ROOT,BASE,checksum,read_jsonl
from grpo_small_common import save,load_frozen

VERSION='grpo-aws200-v1'
COMMON={'unique_training_prompts':200,'train_hours':0,'save_steps':10,'save_total_limit':6,
        'max_completion_tokens':2048,'context_limit':5120,'train_microbatch_size':1}
COMPAT=[{'id':f'compatibility-{g}g','input_mode':'explain','reward_mode':'current','generations':g,
        'steps':2,'unique_training_prompts':8,'train_hours':0,'save_steps':2,
        'max_completion_tokens':2048,'context_limit':5120,'train_microbatch_size':1} for g in [3,8]]
ARMS=[
    {**COMMON,'id':'sql-current-3g-50s','input_mode':'sql','reward_mode':'current','generations':3,'steps':50},
    {**COMMON,'id':'explain-current-3g-50s','input_mode':'explain','reward_mode':'current','generations':3,'steps':50},
    {**COMMON,'id':'explain-speed-3g-100s','input_mode':'explain','reward_mode':'speed','generations':3,'steps':100,'intermediate_step':50},
    {**COMMON,'id':'explain-speed-8g-50s','input_mode':'explain','reward_mode':'speed','generations':8,'steps':50},
]
EVALUATIONS=[
    {'id':'base-sql','input_mode':'sql','adapter':None},
    {'id':'base-explain','input_mode':'explain','adapter':None},
    {'id':'sql-current-3g-50s','input_mode':'sql','adapter':'sql-current-3g-50s/adapter'},
    {'id':'explain-current-3g-50s','input_mode':'explain','adapter':'explain-current-3g-50s/adapter'},
    {'id':'explain-speed-3g-50s','input_mode':'explain','adapter':'explain-speed-3g-100s/step50-adapter'},
    {'id':'explain-speed-3g-100s','input_mode':'explain','adapter':'explain-speed-3g-100s/adapter'},
    {'id':'explain-speed-8g-50s','input_mode':'explain','adapter':'explain-speed-8g-50s/adapter'},
]
ACTIVE={};ACTIVE_LOCK=threading.Lock();ABORT=threading.Event()


def configure():
    import grpo_small_suite as suite
    suite.VERSION=VERSION;suite.ARMS=ARMS;suite.EVALUATIONS=EVALUATIONS
    suite.COMPLETION_TOKENS=2048;suite.CONTEXT_LIMIT=5120
    return suite


class MeasurementGate:
    """Cross-process RW barrier: verification shares, timing excludes all SQL work."""
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.local=threading.local();self.writer=threading.RLock()

    @contextlib.contextmanager
    def hold(self,exclusive=False):
        mode=getattr(self.local,'mode',None)
        if mode is not None:
            if exclusive and mode!='exclusive':raise RuntimeError('Cannot upgrade a live shared measurement lock')
            yield;return
        with self.writer if exclusive else contextlib.nullcontext():
            with self.path.open('a') as stream:
                fcntl.flock(stream,fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
                self.local.mode='exclusive' if exclusive else 'shared'
                try:yield
                finally:self.local.mode=None;fcntl.flock(stream,fcntl.LOCK_UN)

    def __enter__(self):
        context=self.hold(True);self.local.contexts=getattr(self.local,'contexts',[])+[context]
        return context.__enter__()

    def __exit__(self,*args):return self.local.contexts.pop().__exit__(*args)


def install_gate(directory):
    sys.path.insert(0,str(ROOT/'duckrl'))
    from duckrl import env
    gate=MeasurementGate(directory/'measurement.lock')
    env._TIMING_LOCK=gate
    def shared(function):
        def guarded(*args,**kwargs):
            with gate.hold():return function(*args,**kwargs)
        return guarded
    for name in ['_verify_rewrite','_run','profile_json','plan_fingerprint','parse_select']:
        setattr(env,name,shared(getattr(env,name)))
    import colab_grpo as core
    timing_pool=core.timing_pool
    def isolated_pool(*args,**kwargs):
        with gate:return timing_pool(*args,**kwargs)
    core.timing_pool=isolated_pool


def one(directory,action,arm=None,evaluation=None,vllm=False):
    suite=configure()
    if action=='contexts':return suite.prepare_contexts(directory)
    install_gate(directory)
    if action=='compatibility-arm':
        suite.ARMS=COMPAT
        return suite.train_arm(directory,arm,False,train_hours=0)
    if action=='probe':return suite.train_arm(directory,'vllm-probe',True,True,train_hours=0)
    if action=='train':return suite.train_arm(directory,arm,vllm)
    return suite.generate(directory,evaluation)


def execute(directory,action,*,gpu,arm=None,evaluation=None,vllm=False):
    if ABORT.is_set():raise RuntimeError('Another pilot failed; stopping remaining work')
    environment=os.environ.copy();environment.update(CUDA_VISIBLE_DEVICES=str(gpu),OMP_NUM_THREADS='2',MKL_NUM_THREADS='2',OPENBLAS_NUM_THREADS='2')
    command=[sys.executable,'-u',__file__,action,'--directory',str(directory)]
    if arm:command+=['--arm',arm]
    if evaluation:command+=['--evaluation',evaluation]
    if vllm:command+=['--vllm']
    log_name=action+'-'+(arm or evaluation or str(gpu))
    # Give each trainer disjoint CPU cores; the SQL barrier also prevents
    # concurrent verification during any reward timing or resource profile.
    cpus=sorted(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else []
    affinity=cpus[gpu*len(cpus)//4:(gpu+1)*len(cpus)//4]
    if affinity:command=['taskset','-c',','.join(map(str,affinity)),*command]
    with (directory/(log_name+'.log')).open('a') as log:
        with ACTIVE_LOCK:
            if ABORT.is_set():raise RuntimeError('Another pilot failed before worker startup')
            process=subprocess.Popen(command,env=environment,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            ACTIVE[process.pid]=process
        try:
            code=process.wait()
            if code:
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                raise subprocess.CalledProcessError(code,command)
        finally:
            with ACTIVE_LOCK:ACTIVE.pop(process.pid,None)


def run(directory,backend):
    from concurrent.futures import ThreadPoolExecutor,as_completed
    configure();manifest,train,validation=load_frozen(directory/'inputs')
    if len(train)!=200 or len(validation)!=32:raise ValueError('Wrong pilot size')
    hardware=subprocess.check_output(['nvidia-smi','--query-gpu=name,memory.total','--format=csv,noheader'],text=True).strip().splitlines()
    if len(hardware)!=4 or any('L4' not in row for row in hardware):raise ValueError('Four L4 GPUs required')
    status={'version':VERSION,'status':'running','hardware':hardware,'completed':[],'runtime_cap_seconds':None,'arms':ARMS,'test_queries_used':0}
    lock=threading.Lock()
    def update(**fields):
        with lock:status.update(fields);save(directory/'status.json',status)
    update(stage='compatibility-probe')
    # Use a Transformers fallback uniformly if the audited vLLM probe fails.
    if backend=='auto':
        try:execute(directory,'probe',gpu=0);backend='vllm'
        except subprocess.CalledProcessError:backend='transformers'
    update(stage='training',training_backend=backend)
    def worker(index,arm):
        if index<2:execute(directory,'generate',gpu=index,evaluation=['base-sql','base-explain'][index])
        execute(directory,'train',gpu=index,arm=arm['id'],vllm=backend=='vllm')
        for e in EVALUATIONS:
            if e['adapter'] and e['adapter'].split('/')[0]==arm['id']:
                execute(directory,'generate',gpu=index,evaluation=e['id'])
        with lock:status['completed'].append(arm['id']);save(directory/'status.json',status)
    pool=ThreadPoolExecutor(4)
    try:
        try:
            futures=[pool.submit(worker,i,a) for i,a in enumerate(ARMS)]
            for future in as_completed(futures):future.result()
        except BaseException:
            ABORT.set()
            with ACTIVE_LOCK:
                for process in ACTIVE.values():
                    try:os.killpg(process.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
            raise
        finally:pool.shutdown(wait=True,cancel_futures=True)
        initial=[json.loads((directory/'arms'/a['id']/'grpo_training.json').read_text())['initial_adapter_sha256'] for a in ARMS]
        if len(set(initial))!=1:raise ValueError('Pilot initializations differ')
        update(status='generation_complete',stage='ready-for-cpu-validation',initial_adapter_sha256=initial[0])
    except BaseException as error:
        update(status='needs_attention',error=f'{type(error).__name__}: {error}')
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['contexts','compatibility','compatibility-arm','probe','train','generate','run'])
    parser.add_argument('--directory',type=Path,required=True);parser.add_argument('--arm');parser.add_argument('--evaluation');parser.add_argument('--vllm',action='store_true')
    parser.add_argument('--backend',choices=['auto','vllm','transformers'],default='auto')
    args=parser.parse_args();directory=args.directory.resolve();directory.mkdir(parents=True,exist_ok=True)
    if args.action=='compatibility':
        for arm in COMPAT:execute(directory,'compatibility-arm',gpu=0,arm=arm['id'])
        receipts=[json.loads((directory/'arms'/a['id']/'grpo_training.json').read_text()) for a in COMPAT]
        if any(r['optimizer_steps']!=2 for r in receipts):raise ValueError('Compatibility update count differs')
        save(directory/'status.json',{'version':VERSION,'status':'compatibility_complete','optimizer_steps_per_configuration':2,
            'candidate_counts':[3,8],'gpu':receipts[0]['gpu'],'test_queries_used':0})
    elif args.action=='run':run(directory,args.backend)
    else:one(directory,args.action,args.arm,args.evaluation,args.vllm)


if __name__=='__main__':main()
