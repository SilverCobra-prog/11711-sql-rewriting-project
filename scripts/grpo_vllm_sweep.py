"""Sequential one-L4 vLLM memory configurations with full two-update audits."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from grpo_common import ROOT,checksum
from grpo_small_common import save

COMMON={'language_model_only':True,'limit_mm_per_prompt':{'image':0,'video':0},
        'enable_chunked_prefill':True,'mm_processor_cache_gb':0}
CONFIGS=[
    {'id':'text-eager-2seq-45pct',**COMMON,'enforce_eager':True,'max_num_seqs':2,'max_num_batched_tokens':1024,'gpu_memory_utilization':.45},
    {'id':'text-eager-4seq-50pct',**COMMON,'enforce_eager':True,'max_num_seqs':4,'max_num_batched_tokens':1024,'gpu_memory_utilization':.50},
    {'id':'text-eager-4seq-55pct',**COMMON,'enforce_eager':True,'max_num_seqs':4,'max_num_batched_tokens':2048,'gpu_memory_utilization':.55},
    {'id':'text-graphs-2seq-55pct',**COMMON,'enforce_eager':False,'max_num_seqs':2,'max_num_batched_tokens':1024,'gpu_memory_utilization':.55},
]


def probe(directory,identifier,generations):
    import grpo_aws200 as pilot
    import grpo_small_suite as suite
    from transformers import set_seed
    pilot.configure();pilot.install_gate(directory)
    arm={**pilot.COMMON,'id':identifier+f'-{generations}g','input_mode':'explain','reward_mode':'current','generations':generations,
         'steps':2,'unique_training_prompts':8,'train_hours':0,'save_steps':2}
    core=suite.configure(directory,arm)
    run=directory/'arms'/arm['id'];run.mkdir(parents=True,exist_ok=True)
    from grpo_common import read_jsonl
    rows=read_jsonl(directory/'contexts/train_explain_analyze.jsonl')[:8]
    (run/'train_explain_analyze.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    sys.path.insert(0,str(ROOT/'duckrl'))
    from duckrl import env
    from grpo_small_common import install_measurement_audit
    install_measurement_audit(env,run/'duckdb-audit')
    set_seed(0)
    core.train(run,run/'train',2,0,directory/'dbs',16,1e-5,vllm_rollouts=True,
        verification_workers=2,vllm_probe=True,pilot=arm)
    receipt=json.loads((run/'grpo_training.json').read_text())
    audit=json.loads((run/'vllm-probe.json').read_text())
    if receipt['optimizer_steps']!=2 or not audit['passed']:raise ValueError('Two-update compatibility evidence incomplete')
    weights=run/'train/adapter';target=run/'adapter'
    if not target.exists():__import__('shutil').copytree(weights,target)


def sweep(directory):
    started=time.monotonic();records=[];winner=None
    for config in CONFIGS:
        identifier=config['id'];overrides={k:v for k,v in config.items() if k!='id'}
        result={'id':identifier,'engine_overrides':overrides,'passed':False,'groups':{}}
        for group in [3,8]:
            run=directory/'arms'/(identifier+f'-{group}g')
            run.mkdir(parents=True,exist_ok=True)
            save(run/'engine-config.json',overrides)
            environment={**os.environ,'CUDA_VISIBLE_DEVICES':'0','GRPO_VLLM_ENGINE_OVERRIDES':json.dumps(overrides),
                'OMP_NUM_THREADS':'2','MKL_NUM_THREADS':'2','OPENBLAS_NUM_THREADS':'2','VLLM_LOGGING_LEVEL':'INFO'}
            save(directory/'status.json',{'status':'vllm_sweep_running','configuration':identifier,
                'group_size':group,'completed_configurations':records,'test_queries_used':0})
            with (run/'probe.log').open('a') as log:
                process=subprocess.Popen([sys.executable,'-u',__file__,'probe','--directory',str(directory),
                    '--configuration',identifier,'--generations',str(group)],env=environment,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
                stopped=threading.Event()
                def telemetry():
                    with (run/'gpu-memory.jsonl').open('a') as stream:
                        while not stopped.is_set():
                            sample=subprocess.run(['nvidia-smi','--query-gpu=timestamp,memory.used,memory.total,utilization.gpu,utilization.memory',
                                '--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=10)
                            stream.write(json.dumps({'monotonic':time.monotonic(),'raw_csv':sample.stdout.strip(),'returncode':sample.returncode})+'\n');stream.flush()
                            stopped.wait(2)
                thread=threading.Thread(target=telemetry,daemon=True);thread.start()
                code=process.wait()
                stopped.set();thread.join(timeout=12)
            if code:
                try:os.killpg(process.pid,__import__('signal').SIGKILL)
                except ProcessLookupError:pass
                result['groups'][str(group)]={'status':'failed','exit_code':code}
                # Changing vLLM scheduling cannot fix a shared comparison failure.
                # Keep the completed training evidence and release paid compute.
                if (run/'grpo_training.json').exists() and not (run/'rollout_benchmark.json').exists():
                    save(directory/'vllm-sweep.json',{'status':'comparison_failed','configuration':identifier,
                        'group_size':group,'test_queries_used':0,'seconds':time.monotonic()-started})
                    raise RuntimeError('Training passed but generation comparison failed; stop rather than repeat across configurations')
                break
            result['groups'][str(group)]={'status':'passed','audit':json.loads((run/'vllm-probe.json').read_text()),
                'generation_benchmark':json.loads((run/'rollout_benchmark.json').read_text())}
        result['passed']=all(result['groups'].get(str(g),{}).get('status')=='passed' for g in [3,8])
        if result['passed']:
            result['minimum_generation_speedup']=min(result['groups'][str(g)]['generation_benchmark']['generation_speedup'] for g in [3,8])
        records.append(result)
        save(directory/'vllm-sweep.json',{'status':'running','configurations':records,'seconds':time.monotonic()-started})
        if result['passed']:
            if winner is None or result['minimum_generation_speedup']>winner['minimum_generation_speedup']:winner=result
            # Stop once a functioning configuration is demonstrated for both
            # rollout group sizes; this is a feasibility sweep, not exhaustive tuning.
            if result['minimum_generation_speedup']>=1:break
    selected='vllm'
    if winner and winner['minimum_generation_speedup']<1:
        # A working engine need not be the cheaper engine. Validate the baseline
        # training shapes before selecting it for the larger pilots.
        selected='transformers'
        with (directory/'transformers-compatibility.log').open('a') as log:
            subprocess.run([sys.executable,'-u',str(ROOT/'scripts/grpo_aws200.py'),'compatibility','--directory',str(directory)],
                env={**os.environ,'CUDA_VISIBLE_DEVICES':'0'},stdout=log,stderr=subprocess.STDOUT,check=True)
    final={'status':'sweep_complete' if winner else 'no_working_configuration','configurations':records,
        'winner':winner,'seconds':time.monotonic()-started,'test_queries_used':0,
        'selected_backend':selected,'selection_reason':'Use a working vLLM configuration only when both fixed-length generation measurements are at least as fast as Transformers; this does not prove end-to-end speedup',
        'scope':'Feasibility on two updates each for 3/8 candidates; throughput is fixed-length generation, not full training speedup'}
    save(directory/'vllm-sweep.json',final);save(directory/'status.json',final)
    if winner is None:raise RuntimeError('No vLLM configuration passed both two-update audits')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=['probe','sweep'])
    parser.add_argument('--directory',type=Path,required=True);parser.add_argument('--configuration');parser.add_argument('--generations',type=int)
    args=parser.parse_args()
    if args.action=='probe':probe(args.directory,args.configuration,args.generations)
    else:sweep(args.directory)


if __name__=='__main__':main()
