# /// script
# requires-python = ">=3.11"
# dependencies = ["boto3", "botocore[crt]"]
# ///
"""Launch one automatically released four-L4 SageMaker training job.

No project wall-clock cap. AWS requires an explicit positive runtime here, so
the discovered account/service maximum applies. Source, frozen inputs and prepared DBs are uploaded before allocation.
"""
import argparse
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tarfile
import uuid
import zipfile

import boto3
from botocore.config import Config
from grpo_common import ROOT,BASE,checksum
from grpo_small_common import save,load_frozen
from grpo_aws200 import VERSION,ARMS,COMPAT
import run_colab_grpo as legacy

ACCOUNT='617847241307';REGION='us-east-2'
BUCKET='sql-rewriting-data-617847241307-use2-20261122'
IMAGE='763104351884.dkr.ecr.us-east-2.amazonaws.com/pytorch-training@sha256:97bfa9abd3a499ec60c48df7559432ff1ed37b1dffac7608457026e44428cc13'
INSTANCE='ml.g6.12xlarge'
WORK=BASE/'results'/VERSION


def create_payload():
    frozen,train,validation=load_frozen(BASE/'grpo/aws200-v1')
    if len(train)!=200 or len(validation)!=32:raise ValueError('Wrong frozen population')
    run=WORK/'payload/run'
    if not (run/'preflight.json').exists():raise ValueError('Prepare local contexts/databases first')
    if checksum(run/'inputs/manifest.json')!=checksum(BASE/'grpo/aws200-v1/manifest.json'):
        raise ValueError('Prepared inputs differ from the frozen manifest')
    original=legacy.SCRIPTS
    legacy.SCRIPTS=tuple(dict.fromkeys([*original,'grpo_small_suite.py','grpo_small_common.py','grpo_aws200.py','grpo_vllm_sweep.py']))
    try:source,_=legacy.bundle()
    finally:legacy.SCRIPTS=original
    (WORK/'source-bundle.zip').write_bytes(source)
    with zipfile.ZipFile(io.BytesIO(source)) as archive:
        for name in archive.namelist():
            if name.endswith('.py'):compile(archive.read(name),name,'exec')
        repository=WORK/'payload/11711-sql-rewriting-project';repository.mkdir(parents=True,exist_ok=True)
        archive.extractall(repository)
    kernel=WORK/'kernel'
    receipt=json.loads((kernel/'receipt.json').read_text())
    wheel=kernel/receipt['filename']
    if checksum(wheel)!=receipt['sha256']:raise ValueError('Cached kernel changed')
    package=WORK/'payload.tar.gz'
    with tarfile.open(package,'w:gz') as archive:
        archive.add(repository,arcname='11711-sql-rewriting-project')
        archive.add(run,arcname=VERSION,filter=lambda t:None if Path(t.name).suffix=='.wal' else t)
        archive.add(wheel,arcname='kernel/'+wheel.name)
        archive.add(kernel/'receipt.json',arcname='kernel/receipt.json')
    return package


def role_documents(name,prefix):
    trust={'Version':'2012-10-17','Statement':[{'Effect':'Allow','Principal':{'Service':'sagemaker.amazonaws.com'},
        'Action':'sts:AssumeRole','Condition':{'StringEquals':{'aws:SourceAccount':ACCOUNT},
        'ArnLike':{'aws:SourceArn':f'arn:aws:sagemaker:{REGION}:{ACCOUNT}:training-job/{name}'}}}]}
    policy={'Version':'2012-10-17','Statement':[
        {'Effect':'Allow','Action':['s3:GetBucketLocation','s3:ListBucket'],'Resource':f'arn:aws:s3:::{BUCKET}'},
        {'Effect':'Allow','Action':['s3:GetObject','s3:PutObject','s3:AbortMultipartUpload','s3:ListMultipartUploadParts'],'Resource':f'arn:aws:s3:::{BUCKET}/{prefix}/*'},
        {'Effect':'Allow','Action':'s3:DeleteObject','Resource':f'arn:aws:s3:::{BUCKET}/{prefix}/checkpoints/*'},
        {'Effect':'Allow','Action':'ecr:GetAuthorizationToken','Resource':'*'},
        {'Effect':'Allow','Action':['ecr:BatchGetImage','ecr:GetDownloadUrlForLayer','ecr:BatchCheckLayerAvailability'],
         'Resource':f'arn:aws:ecr:{REGION}:763104351884:repository/pytorch-training'},
        {'Effect':'Allow','Action':['logs:CreateLogGroup'],'Resource':f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs'},
        {'Effect':'Allow','Action':['logs:CreateLogStream','logs:PutLogEvents','logs:DescribeLogStreams'],
         'Resource':f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs:*'},
    ]}
    return trust,policy


def launch(compatibility=False, sweep=False):
    if not compatibility and not sweep and (WORK/'USER_HOLD_FULL_TRAINING').exists():
        raise RuntimeError('Full training is held by the user; explicit authorization is required before removing the hold')
    cfg=Config(connect_timeout=10,read_timeout=60,retries={'total_max_attempts':3,'mode':'standard'},
               max_pool_connections=8,user_agent_appid='AWSSkill-SageMaker')
    session=boto3.Session(profile_name='default',region_name=REGION)
    if session.client('sts',config=cfg).get_caller_identity()['Account']!=ACCOUNT:raise ValueError('Wrong AWS account')
    instance='ml.g6.4xlarge' if sweep else 'ml.g6.2xlarge' if compatibility else INSTANCE
    quota_code='L-07B51BA0' if sweep else 'L-A1025C0C' if compatibility else 'L-50B5B169'
    quotas=session.client('service-quotas',config=cfg)
    quota=quotas.get_service_quota(ServiceCode='sagemaker',QuotaCode=quota_code)['Quota']
    if quota['Value']<1:raise ValueError('Four-L4 training quota unavailable')
    runtime_quotas=[q for page in quotas.get_paginator('list_service_quotas').paginate(ServiceCode='sagemaker')
                    for q in page['Quotas'] if q['QuotaName']=='Longest run time for a training job']
    if len(runtime_quotas)!=1:raise ValueError('Cannot verify AWS-required account runtime ceiling')
    service_runtime=int(runtime_quotas[0]['Value'])
    sm=session.client('sagemaker',config=cfg);s3=session.client('s3',config=cfg);iam=session.client('iam',config=cfg)
    existing=WORK/('vllm-sweep-launch.json' if sweep else 'compatibility-launch.json' if compatibility else 'launch.json')
    if existing.exists():
        old=json.loads(existing.read_text());current=sm.describe_training_job(TrainingJobName=old['job_name'])
        raise ValueError('Existing pilot submission: '+current['TrainingJobStatus']+'; inspect before launching again')
    package=create_payload()
    if not compatibility and not sweep:
        proof=json.loads((WORK/'compatibility-ok.json').read_text())
        if proof['source_bundle_sha256']!=checksum(WORK/'source-bundle.zip') or proof['optimizer_steps']!=2 or proof['candidate_counts']!=[3,8]:
            raise ValueError('A successful compatibility test of this exact source is required')
        if proof['input_manifest_sha256']!=checksum(BASE/'grpo/aws200-v1/manifest.json'):
            raise ValueError('Frozen inputs changed after compatibility')
        if proof['kernel_sha256']!=json.loads((WORK/'kernel/receipt.json').read_text())['sha256']:
            raise ValueError('Kernel changed after compatibility')
    name='qwen-grpo200-'+('sweep-' if sweep else 'compat-' if compatibility else '')+datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')+'-'+uuid.uuid4().hex[:6]
    prefix='datasets/v1/experiments/'+VERSION+'/'+name
    role_name='QwenGrpo200-'+name.removeprefix('qwen-grpo200-')
    trust,policy=role_documents(name,prefix)
    from grpo_vllm_sweep import CONFIGS
    sweep_arms=[{'id':c['id']+f'-{g}g'} for c in CONFIGS for g in [3,8]]+COMPAT
    backend=proof.get('backend','transformers') if not compatibility and not sweep else 'vllm' if sweep else 'transformers'
    settings={'job_name':name,'version':VERSION,'region':REGION,'bucket':BUCKET,'prefix':prefix,
        'image':IMAGE,'instance_type':instance,'instance_count':1,'gpu_count':1 if compatibility or sweep else 4,'arms':ARMS,
        'mode':'vllm_sweep' if sweep else 'compatibility' if compatibility else 'pilots','active_arms':sweep_arms if sweep else COMPAT if compatibility else ARMS,
        'backend':backend,'engine_overrides':proof.get('engine_overrides') if not compatibility and not sweep else None,
        'backend_reason':'Selected by an audited two-update test on both candidate group sizes' if not compatibility and not sweep else 'Single-L4 backend compatibility testing',
        'payload_sha256':checksum(package),'source_bundle_sha256':checksum(WORK/'source-bundle.zip'),
        'runtime_cap_seconds':None,'aws_required_max_runtime_seconds':service_runtime,
        'training_prompts_per_arm':200,'validation_queries':32,'test_queries_used':0,
        'hourly_compute_usd':'1.654' if sweep else '1.222' if compatibility else '5.752','created_utc':datetime.now(timezone.utc).isoformat()}
    save(WORK/'launch-preview.json',settings);save(WORK/'role-trust.json',trust);save(WORK/'role-permissions.json',policy)
    # All material input transfers finish before any GPU job is submitted.
    for path,key in [(package,'payload.tar.gz'),(ROOT/'scripts/aws200_bootstrap.py','bootstrap.py'),(WORK/'launch-preview.json','launch.json')]:
        s3.upload_file(str(path),BUCKET,prefix+'/inputs/'+key,ExtraArgs={'ServerSideEncryption':'AES256'})
    role=iam.create_role(RoleName=role_name,AssumeRolePolicyDocument=json.dumps(trust),
        Description='Single matched 200-query SQL rewrite training experiment',Tags=[{'Key':'Project','Value':'sql-rewriting'},{'Key':'Experiment','Value':VERSION}])['Role']
    iam.put_role_policy(RoleName=role_name,PolicyName='PilotTrainingArtifacts',PolicyDocument=json.dumps(policy))
    request={'TrainingJobName':name,'RoleArn':role['Arn'],
        'AlgorithmSpecification':{'TrainingImage':IMAGE,'TrainingInputMode':'File',
            'ContainerEntrypoint':['python3','-u','/opt/ml/input/data/payload/bootstrap.py']},
        'InputDataConfig':[{'ChannelName':'payload','DataSource':{'S3DataSource':{'S3DataType':'S3Prefix',
            'S3Uri':f's3://{BUCKET}/{prefix}/inputs/','S3DataDistributionType':'FullyReplicated'}}}],
        'OutputDataConfig':{'S3OutputPath':f's3://{BUCKET}/{prefix}/output/'},
        'CheckpointConfig':{'S3Uri':f's3://{BUCKET}/{prefix}/checkpoints/','LocalPath':'/opt/ml/checkpoints'},
        'ResourceConfig':{'InstanceType':instance,'InstanceCount':1,'VolumeSizeInGB':200},
        'StoppingCondition':{'MaxRuntimeInSeconds':service_runtime},'EnableManagedSpotTraining':False,
        'Environment':{'AWS_SDK_UA_APP_ID':'AWSSkill-SageMaker','HF_HUB_DISABLE_TELEMETRY':'1'},
        'ProfilerConfig':{'DisableProfiler':True},
        'Tags':[{'Key':'Project','Value':'sql-rewriting'},{'Key':'Experiment','Value':VERSION}]}
    save(WORK/('vllm-sweep-request.json' if sweep else 'compatibility-request.json' if compatibility else 'request.json'),request)
    # IAM propagation is checked by bounded retries of the idempotent same name.
    import time
    for attempt in range(6):
        try:response=sm.create_training_job(**request);break
        except sm.exceptions.ResourceLimitExceeded:raise
        except Exception as error:
            if 'role' not in str(error).lower() or 'assume' not in str(error).lower() or attempt==5:raise
            time.sleep(5)
    settings.update(role_arn=role['Arn'],training_job_arn=response['TrainingJobArn'])
    save(existing,settings)
    status={'status':'vllm_sweep_submitted' if sweep else 'compatibility_submitted' if compatibility else 'submitted',**settings}
    save(BASE/'grpo_aws200.status.json',status)
    main_bench=WORK.resolve().parents[1]
    if main_bench!=BASE:save(main_bench/'grpo_aws200.status.json',status)
    print(json.dumps({'job_name':name,'training_job_arn':response['TrainingJobArn'],'console':f'https://{REGION}.console.aws.amazon.com/sagemaker/home?region={REGION}#/jobs/{name}'}),flush=True)
    return settings


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=['package','launch']);parser.add_argument('--compatibility',action='store_true');parser.add_argument('--sweep',action='store_true');args=parser.parse_args()
    WORK.mkdir(parents=True,exist_ok=True)
    if args.action=='package':print(create_payload())
    else:launch(args.compatibility,args.sweep)


if __name__=='__main__':main()
