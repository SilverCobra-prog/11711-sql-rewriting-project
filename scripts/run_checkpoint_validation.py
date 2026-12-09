"""Run the three final pilot adapters on validation, then paired local metrics."""
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import time

from launch_reward_penalty_pilot import aws, ACCOUNT, REGION, BUCKET, PREFIX, ROLE, IMAGE, SCRIPTS
from prepare_reward_penalty_pilot import CHANNELS
from measure_checkpoint_validation import WORK, ARMS, ROOT, report

DEST = PREFIX + '/checkpoint-validation-v8'
STATE = WORK / 'evaluation_state.json'


def save(state):
    state['updated_utc']=datetime.now(timezone.utc).isoformat()
    temp=STATE.with_suffix('.tmp');temp.write_text(json.dumps(state,indent=2));temp.replace(STATE)


def source_package():
    directory=WORK/'input/source';directory.mkdir(parents=True,exist_ok=True)
    names=set(SCRIPTS)|{'evaluate_penalty_model.py','aws_penalty_validation_job.py'}
    files={f'scripts/{name}':(ROOT/'scripts'/name).read_bytes() for name in names}
    files.update({str(p.relative_to(ROOT)):p.read_bytes() for p in (ROOT/'duckrl/duckrl').glob('*.py')})
    with tarfile.open(directory/'project.tar.gz','w:gz') as archive:
        for name,data in sorted(files.items()):
            info=tarfile.TarInfo('project/'+name);info.size=len(data);archive.addfile(info,io.BytesIO(data))
    (directory/'bootstrap.py').write_text("import os,tarfile,runpy\nos.makedirs('/opt/ml/code',exist_ok=True)\nwith tarfile.open('/opt/ml/input/data/source/project.tar.gz') as a:a.extractall('/opt/ml/code',filter='data')\nrunpy.run_path('/opt/ml/code/project/scripts/aws_penalty_validation_job.py',run_name='__main__')\n")
    (WORK/'source_receipt.json').write_text(json.dumps({name:hashlib.sha256(data).hexdigest() for name,data in files.items()},indent=2))
    return directory


def launch(state):
    if aws('sts','get-caller-identity')['Account']!=ACCOUNT:raise ValueError('Wrong AWS account')
    prep=ROOT/'benchmarks/results/reward-penalty-validation-v8/prepared'
    rows=[json.loads(l) for l in (prep/'validation_tasks.jsonl').read_text().splitlines()]
    remote=WORK/'input/validation';remote.mkdir(parents=True,exist_ok=True)
    native={filename:channel for filename,(channel,_) in CHANNELS.items()}
    exported=[]
    for row in rows:
        r={k:v for k,v in row.items() if k!='local_database'}
        if '/databases/' in r['database']:
            filename=Path(r['database']).name
            r['database']='/opt/ml/input/data/'+native[filename]+'/'+filename
        exported.append(r)
    (remote/'validation_tasks.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in exported))
    manifest=json.loads((prep/'manifest.json').read_text())
    manifest['tasks_sha256']=hashlib.sha256((remote/'validation_tasks.jsonl').read_bytes()).hexdigest()
    (remote/'manifest.json').write_text(json.dumps(manifest,indent=2))
    source=source_package()
    aws('s3','sync',str(source),f's3://{BUCKET}/{DEST}/input/source/','--only-show-errors',parse=False)
    aws('s3','sync',str(remote),f's3://{BUCKET}/{DEST}/input/validation/','--only-show-errors',parse=False)
    aws('s3','sync',str(prep/'fixtures'),f's3://{BUCKET}/{DEST}/input/validation/fixtures/','--only-show-errors',parse=False)
    jobs=state.setdefault('jobs',[dict(name='sql-ckpt-val-20261209-'+slug,arm=arm,instance=shape)
        for slug,arm,shape in zip(('200','400','600','740'),ARMS,('ml.g7e.2xlarge','ml.g7e.4xlarge','ml.g7e.8xlarge','ml.g7e.12xlarge'))])
    trust=aws('iam','get-role','--role-name',ROLE)['Role']['AssumeRolePolicyDocument']
    live={j['TrainingJobName'] for j in aws('sagemaker','list-training-jobs','--name-contains','sql-')['TrainingJobSummaries'] if j['TrainingJobStatus'] in ('InProgress','Stopping')}
    condition=trust['Statement'][0]['Condition']['ArnLike']
    old=condition['aws:SourceArn'];old=old if isinstance(old,list) else [old]
    condition['aws:SourceArn']=list(dict.fromkeys([a for a in old if a.rsplit('/',1)[-1] in live]+[f'arn:aws:sagemaker:{REGION}:{ACCOUNT}:training-job/'+j['name'] for j in jobs]))
    policy=aws('iam','get-role-policy','--role-name',ROLE,'--policy-name','RewardPilotScopedAccess')['PolicyDocument']
    archive_prefix = 'archives/ministral-rl-checkpoint185-20261206/checkpoints/'
    adapter_prefixes = [archive_prefix + arm + '/checkpoint/' for arm in ARMS]
    policy['Statement'].extend([
        dict(Effect='Allow', Action=['s3:ListBucket'], Resource=f'arn:aws:s3:::{BUCKET}',
             Condition={'StringLike': {'s3:prefix': [prefix + '*' for prefix in adapter_prefixes]}}),
        dict(Effect='Allow', Action=['s3:GetObject'],
             Resource=[f'arn:aws:s3:::{BUCKET}/{prefix}*' for prefix in adapter_prefixes]),
    ])
    for statement in policy['Statement']:
        if 'logs:CreateLogStream' in statement['Action']:
            resources=statement['Resource'];resources=resources if isinstance(resources,list) else [resources]
            statement['Resource']=list(dict.fromkeys(resources+[f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs:log-stream:{j["name"]}/*' for j in jobs]))
    findings=aws('accessanalyzer','validate-policy','--policy-type','IDENTITY_POLICY','--policy-document',json.dumps(policy))['findings']
    if any(f['findingType'] in ('ERROR','SECURITY_WARNING') for f in findings):raise ValueError('Policy validation failed')
    aws('iam','update-assume-role-policy','--role-name',ROLE,'--policy-document',json.dumps(trust))
    aws('iam','put-role-policy','--role-name',ROLE,'--policy-name','RewardPilotScopedAccess','--policy-document',json.dumps(policy))
    save(state)
    def channel(name,uri):return dict(ChannelName=name,DataSource={'S3DataSource':dict(S3DataType='S3Prefix',S3Uri=uri,S3DataDistributionType='FullyReplicated')},InputMode='File')
    for job in jobs:
        inputs=[channel('source',f's3://{BUCKET}/{DEST}/input/source/'),channel('validation',f's3://{BUCKET}/{DEST}/input/validation/'),
                channel('adapter',f's3://{BUCKET}/archives/ministral-rl-checkpoint185-20261206/checkpoints/{job["arm"]}/checkpoint/')]
        inputs.extend(channel(ch,f's3://{BUCKET}/datasets/v1/benchmarks/{relative}') for ch,relative in CHANNELS.values())
        request=dict(TrainingJobName=job['name'],RoleArn=f'arn:aws:iam::{ACCOUNT}:role/{ROLE}',
            AlgorithmSpecification=dict(TrainingImage=IMAGE,TrainingInputMode='File',ContainerEntrypoint=['python','-u','/opt/ml/input/data/source/bootstrap.py']),
            InputDataConfig=inputs,ResourceConfig=dict(InstanceType=job['instance'],InstanceCount=1,VolumeSizeInGB=200),
            OutputDataConfig=dict(S3OutputPath=f's3://{BUCKET}/{DEST}/{job["arm"]}/output/'),
            CheckpointConfig=dict(S3Uri=f's3://{BUCKET}/{DEST}/{job["arm"]}/responses/',LocalPath='/opt/ml/checkpoints'),
            StoppingCondition=dict(MaxRuntimeInSeconds=21600),EnableManagedSpotTraining=False,EnableNetworkIsolation=False,
            Environment=dict(AWS_DEFAULT_REGION=REGION,AWS_SDK_UA_APP_ID='AWSSkill-SageMaker',VALIDATION_ARM=job['arm'],CUDA_VISIBLE_DEVICES='0'),
            Tags=[dict(Key='Project',Value='sql-rewriting'),dict(Key='Stage',Value='frozen-validation-no-training')])
        existing=aws('sagemaker','list-training-jobs','--name-contains',job['name'])['TrainingJobSummaries']
        if not any(j['TrainingJobName']==job['name'] for j in existing):
            for attempt in range(12):
                try:aws('sagemaker','create-training-job','--cli-input-json',json.dumps(request));break
                except subprocess.CalledProcessError as error:
                    if attempt==11 or not ('role' in error.stderr.lower() and 'assum' in error.stderr.lower()):raise
                    time.sleep(5)
        job['submitted']=True
        (WORK/(job['name']+'.job.json')).write_text(json.dumps(request,indent=2))
        save(state)
        print('VALIDATION_JOB_SUBMITTED '+json.dumps(job),flush=True)
    state['launch_complete']=True;save(state)


def monitor(state):
    while True:
        for job in state['jobs']:
            remote=aws('sagemaker','describe-training-job','--training-job-name',job['name'])
            job.update(status=remote['TrainingJobStatus'],secondary=remote['SecondaryStatus'],failure=remote.get('FailureReason'))
            if job['status']=='Completed' and not job.get('measured'):
                out=WORK/job['arm'];out.mkdir(exist_ok=True)
                artifact=out/'responses.tar.gz'
                aws('s3','cp',remote['ModelArtifacts']['S3ModelArtifacts'],str(artifact),'--only-show-errors',parse=False)
                with tarfile.open(artifact) as archive:archive.extractall(out,filter='data')
                receipt=json.loads((out/'generation_receipt.json').read_text())
                if receipt['queries']!=100 or receipt['optimizer_updates']!=0:raise ValueError('Invalid inference receipt')
                subprocess.run(['uv','run','--python','3.13','--with','duckdb==1.4.3','python','-u','scripts/measure_checkpoint_validation.py','--arm',job['arm']],cwd=ROOT,check=True)
                job['measured']=True
                save(state)
                print('VALIDATION_MODEL_COMPLETE '+job['arm'],flush=True)
            if job['status'] in ('Failed','Stopped'):
                save(state)
                raise RuntimeError('Validation worker did not complete: '+job['name']+' '+str(job['failure']))
        save(state)
        print(json.dumps(dict(updated=state['updated_utc'],jobs=[{k:j.get(k) for k in ('arm','status','secondary','measured')} for j in state['jobs']])),flush=True)
        if all(j.get('measured') for j in state['jobs']):
            report()
            aws('s3','sync',str(WORK),f's3://{BUCKET}/{DEST}/results/','--exclude','prepared/*','--exclude','input/*','--only-show-errors',parse=False)
            state['complete']=True;save(state)
            print('ALL_FOUR_CHECKPOINTS_COMPLETE',flush=True);return
        time.sleep(30)


def main():
    WORK.mkdir(parents=True,exist_ok=True)
    state=json.loads(STATE.read_text()) if STATE.exists() else {}
    if not state.get('launch_complete'):
        prior = ROOT / 'benchmarks/results/reward-penalty-validation-v8'
        while not all((prior / arm / 'evaluation.jsonl').exists() and len((prior / arm / 'evaluation.jsonl').read_text().splitlines()) == 100 for arm in ('same-plan-0p5', 'same-plan-1p0', 'same-plan-2p0')):
            time.sleep(30)
        launch(state)
    monitor(state)


if __name__=='__main__':main()
