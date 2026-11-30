# /// script
# requires-python = ">=3.11"
# dependencies = ["boto3", "botocore[crt]"]
# ///
"""Verify one-L4 compatibility, launch four pilots, grade on CPU, publish results."""
from datetime import datetime,timezone
import argparse
from decimal import Decimal
import fcntl
import json
from pathlib import Path
import shutil
import subprocess
import time
from urllib.parse import urlparse

import boto3
from botocore.config import Config
from grpo_common import BASE,ROOT,checksum
from grpo_small_common import save
from launch_grpo_aws200 import WORK,ACCOUNT,REGION,BUCKET,launch


def progress(**fields):
    if fields.get('status')!='needs_attention':fields.setdefault('error',None)
    path=BASE/'grpo_aws200.status.json'
    old=json.loads(path.read_text()) if path.exists() else {}
    value={**old,**fields,'updated_utc':datetime.now(timezone.utc).isoformat()}
    save(path,value)
    mirror=WORK.resolve().parents[1]/path.name
    if mirror!=path:save(mirror,value)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--sweep',action='store_true');args=parser.parse_args()
    WORK.mkdir(parents=True,exist_ok=True)
    lock=(WORK/'supervisor.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cfg=Config(connect_timeout=10,read_timeout=60,retries={'total_max_attempts':3,'mode':'standard'},user_agent_appid='AWSSkill-SageMaker')
    session=boto3.Session(profile_name='default',region_name=REGION)
    sm=session.client('sagemaker',config=cfg);s3=session.client('s3',config=cfg)
    def download_run(settings,target):
        prefix=settings['prefix']+'/artifacts/run/'
        target.mkdir(parents=True,exist_ok=True)
        for page in s3.get_paginator('list_objects_v2').paginate(Bucket=BUCKET,Prefix=prefix):
            for row in page.get('Contents',[]):
                relative=Path(row['Key'][len(prefix):])
                path=target/relative
                if not path.resolve().is_relative_to(target.resolve()):raise ValueError('Unsafe artifact path')
                path.parent.mkdir(parents=True,exist_ok=True)
                s3.download_file(BUCKET,row['Key'],str(path))
    def wait(settings,phase):
        name=settings['job_name'];last=None
        while True:
            state=sm.describe_training_job(TrainingJobName=name)
            fingerprint=(state['TrainingJobStatus'],state['SecondaryStatus'])
            if fingerprint!=last:
                print(phase,*fingerprint,flush=True);last=fingerprint
            progress(status=phase,job_name=name,training_job_arn=state['TrainingJobArn'],
                aws_status=state['TrainingJobStatus'],aws_secondary_status=state['SecondaryStatus'],
                gpu_count=settings['gpu_count'],hourly_compute_usd=settings['hourly_compute_usd'],
                runtime_cap_seconds=None,failure_reason=state.get('FailureReason'))
            if state['TrainingJobStatus']=='Completed':return state
            if state['TrainingJobStatus'] in ('Failed','Stopped'):
                download_run(settings,WORK/(phase+'-partial'))
                raise RuntimeError(phase+': '+state.get('FailureReason',state['TrainingJobStatus']))
            time.sleep(30)
    awake=subprocess.Popen(['/usr/bin/caffeinate','-i','-w',str(__import__('os').getpid())]) if Path('/usr/bin/caffeinate').exists() else None
    try:
        progress(status='preparing_vllm_sweep' if args.sweep else 'preparing_compatibility',gpu_count=0)
        compat_path=WORK/('vllm-sweep-launch.json' if args.sweep else 'compatibility-launch.json')
        compatibility=json.loads(compat_path.read_text()) if compat_path.exists() else launch(compatibility=not args.sweep,sweep=args.sweep)
        compat_state=wait(compatibility,'vllm_sweep' if args.sweep else 'compatibility_training')
        directory=WORK/('vllm-sweep-downloaded' if args.sweep else 'compatibility-downloaded')
        download_run(compatibility,directory)
        verified=json.loads((directory/'status.json').read_text())
        winner=verified.get('winner') if args.sweep else None
        if args.sweep and (verified['status']!='sweep_complete' or not winner or not winner['passed']):raise ValueError('No working vLLM configuration')
        selected_backend=verified.get('selected_backend','vllm') if args.sweep else 'transformers'
        name=winner['id'] if args.sweep and selected_backend=='vllm' else 'compatibility'
        receipts=[json.loads((directory/f'arms/{name}-{g}g/grpo_training.json').read_text()) for g in [3,8]]
        if (not args.sweep and verified['status']!='compatibility_complete') or any(r['optimizer_steps']!=2 or r['stopped_by_wall_clock'] for r in receipts):
            raise ValueError('Compatibility receipt did not prove two completed updates')
        if any(r['vllm_rollouts']!=(selected_backend=='vllm') for r in receipts):raise ValueError('Unexpected compatibility backend')
        if args.sweep:
            for g in [3,8]:
                audit=json.loads((directory/f"arms/{winner['id']}-{g}g/vllm-probe.json").read_text())
                if not audit['passed']:raise ValueError('LoRA synchronization audit failed')
            save(BASE/'grpo_vllm_sweep.summary.json',verified)
        kernel_receipt=WORK/'compatibility-kernel-build.json'
        s3.download_file(BUCKET,compatibility['prefix']+'/artifacts/kernel-build.json',str(kernel_receipt))
        kernel=json.loads(kernel_receipt.read_text())
        if kernel['status']!='ready':raise ValueError('AWS fast kernel check failed')
        save(WORK/'compatibility-ok.json',{'optimizer_steps':2,'source_bundle_sha256':compatibility['source_bundle_sha256'],
            'input_manifest_sha256':checksum(directory/'inputs/manifest.json'),
            'kernel_sha256':kernel['reused_wheel_sha256'],
            'job_name':compatibility['job_name'],'gpu':receipts[0]['gpu'],'candidate_counts':[3,8],
            'backend':selected_backend,'engine_overrides':winner['engine_overrides'] if args.sweep and selected_backend=='vllm' else None})
        if args.sweep:(WORK/'HOLD_FULL_LAUNCH').unlink(missing_ok=True)
        while (WORK/'HOLD_FULL_LAUNCH').exists():
            progress(status='awaiting_vllm_configuration',gpu_released=True,gpu_count=0)
            time.sleep(30)
        path=WORK/'launch.json';settings=json.loads(path.read_text()) if path.exists() else launch(False)
        completed=wait(settings,'training')
        save(WORK/'aws-completion.json',json.loads(json.dumps({'compatibility':compat_state,'pilots':completed},default=str)))
        progress(status='gpu_released_cpu_validation',gpu_released=True,gpu_count=0)
        downloaded=WORK/'downloaded';download_run(settings,downloaded)
        if json.loads((downloaded/'status.json').read_text())['status']!='generation_complete':raise ValueError('Pilot outputs are incomplete')
        model_uri=completed.get('ModelArtifacts',{}).get('S3ModelArtifacts')
        if model_uri:
            parsed=urlparse(model_uri)
            s3.download_file(parsed.netloc,parsed.path.lstrip('/'),str(WORK/'model.tar.gz'))
        with (WORK/'cpu-validation.log').open('a') as log:
            subprocess.run(['uv','run','scripts/evaluate_grpo_small.py','--aws200','--directory',str(downloaded)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        summary=json.loads((downloaded/'small_experiments.summary.json').read_text())
        summary['aws_launch']=settings
        for source,dest in [('small_experiments.csv','grpo_aws200.csv'),('small_experiments.summary.json','grpo_aws200.summary.json')]:
            if source.endswith('.json'):save(BASE/dest,summary)
            else:shutil.copy2(downloaded/source,BASE/dest)
            mirror=WORK.resolve().parents[1]/dest
            if mirror.resolve()!=(BASE/dest).resolve():shutil.copy2(BASE/dest,mirror)
        def cost(state,settings):
            seconds=state.get('BillableTimeInSeconds',state.get('TrainingTimeInSeconds',0))
            return Decimal(str(seconds))*Decimal(settings['hourly_compute_usd'])/Decimal(3600)
        estimate=cost(compat_state,compatibility)+cost(completed,settings)
        progress(status='complete',training_compute_estimate_usd=str(estimate),gpu_released=True,
            cost_scope='Estimate from available AWS billable/training seconds; excludes storage, requests, transfer and possible other billed phases')
        from publish_grpo_small import publish
        publish(aws200=True)
    except BaseException as error:
        progress(status='needs_attention',error=f'{type(error).__name__}: {error}')
        raise
    finally:
        if awake:awake.terminate()


if __name__=='__main__':main()
