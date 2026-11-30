"""SageMaker entry point: install once, run four independent GPUs, save, exit."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import threading
import time


def main():
    import boto3
    from botocore.config import Config
    channel=Path('/opt/ml/input/data/payload')
    settings=json.loads((channel/'launch.json').read_text())
    package=channel/'payload.tar.gz'
    if hashlib.sha256(package.read_bytes()).hexdigest()!=settings['payload_sha256']:
        raise ValueError('Frozen payload checksum differs')
    Path('/content').mkdir(exist_ok=True)
    with tarfile.open(package) as archive:archive.extractall('/content',filter='data')
    repo=Path('/content/11711-sql-rewriting-project');run=Path('/content/grpo-aws200-v1')
    active_arms=settings['active_arms']
    for arm in active_arms:
        train=run/'arms'/arm['id']/'train';train.mkdir(parents=True,exist_ok=True)
        checkpoint=Path('/opt/ml/checkpoints')/arm['id'];checkpoint.mkdir(parents=True,exist_ok=True)
        (train/'checkpoints').symlink_to(checkpoint,target_is_directory=True)
    s3=boto3.client('s3',region_name=settings['region'],config=Config(connect_timeout=10,read_timeout=60,
        retries={'total_max_attempts':3,'mode':'standard'},max_pool_connections=4,user_agent_appid='AWSSkill-SageMaker'))
    stopped=threading.Event();seen={}
    def sync():
        # CheckpointConfig persists training checkpoints separately; do not
        # duplicate optimizer or base-model data in the lightweight log stream.
        roots=[(run,'run'),(Path('/content/qwen-vllm-setup-complete.json'),'kernel-build.json')]
        for root,prefix in roots:
            for path in root.rglob('*') if root.is_dir() else [root]:
                if not path.is_file() or path.is_symlink() or any(n in path.parts for n in ['dbs','checkpoints','adapter','step50-adapter']):continue
                if path.suffix not in ('.json','.jsonl','.log','.csv'):continue
                stat=path.stat();stamp=(stat.st_size,stat.st_mtime_ns)
                if seen.get(str(path))==stamp:continue
                key=prefix+'/'+str(path.relative_to(root)) if root.is_dir() else prefix
                s3.upload_file(str(path),settings['bucket'],settings['prefix']+'/artifacts/'+key)
                seen[str(path)]=stamp
    def periodic():
        while not stopped.wait(60):
            try:sync()
            except Exception as error:print('Artifact sync will retry:',type(error).__name__,flush=True)
    thread=threading.Thread(target=periodic,daemon=True);thread.start()
    try:
        namespace={'__name__':'aws200_install','NOTEBOOK':True,'RUN_DIR':str(run)}
        exec(compile((repo/'scripts/colab_grpo_bootstrap.py').read_text(),'colab_grpo_bootstrap.py','exec'),namespace)
        wheel=next(Path('/content/kernel').glob('*.whl'),None)
        namespace['install'](str(wheel) if wheel else None)
        environment=namespace['ENV'];environment['PYTHONPATH']=str(repo/'scripts')
        if settings.get('engine_overrides'):environment['GRPO_VLLM_ENGINE_OVERRIDES']=json.dumps(settings['engine_overrides'])
        action='compatibility' if settings['mode']=='compatibility' else 'run'
        command=[namespace['PYTHON'],'-u',str(repo/'scripts/grpo_aws200.py'),action,'--directory',str(run),'--backend',settings.get('backend','auto')]
        if settings['mode']=='vllm_sweep':command=[namespace['PYTHON'],'-u',str(repo/'scripts/grpo_vllm_sweep.py'),'sweep','--directory',str(run)]
        subprocess.run(command,cwd=repo,env=environment,check=True)
        # Only small adapters and receipts become model artifacts, not the base.
        model=Path('/opt/ml/model');model.mkdir(exist_ok=True)
        for arm in active_arms:
            source=run/'arms'/arm['id']
            if not (source/'grpo_training.json').exists():continue
            for name in ['adapter','step50-adapter']:
                if (source/name).exists():shutil.copytree(source/name,model/arm['id']/name)
            shutil.copy2(source/'grpo_training.json',model/arm['id']/'grpo_training.json')
        shutil.copy2(run/'status.json',model/'status.json')
        sync()
        print('AWS200_TRAINING_AND_GENERATION_COMPLETE',flush=True)
    except BaseException as error:
        failure=run/'bootstrap-failure.json';failure.parent.mkdir(parents=True,exist_ok=True)
        failure.write_text(json.dumps({'status':'needs_attention','type':type(error).__name__,'message':str(error)}))
        raise
    finally:
        stopped.set();thread.join(timeout=10)
        sync()
        # Exiting the training container completes/fails the job. SageMaker
        # releases compute automatically; no endpoint or warm pool is created.


if __name__=='__main__':main()
