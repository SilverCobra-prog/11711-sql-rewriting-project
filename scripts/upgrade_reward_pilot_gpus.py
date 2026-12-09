"""Wait for faster RTX workers, then hand off verified L40S checkpoints."""
import json
import subprocess
import time
from launch_reward_penalty_pilot import aws, ACCOUNT, BUCKET, REGION, ROLE, PREFIX, WORK, EXPERIMENT, package
from parallel_reward_penalty_pilot import STATE, snapshot, stop, objects

PATH = WORK / 'upgrade_workers.json'


def save(jobs):
    temporary = PATH.with_suffix('.tmp')
    temporary.write_text(json.dumps(jobs, indent=2))
    temporary.replace(PATH)


def main():
    source, _ = package()
    jobs = json.loads(PATH.read_text()) if PATH.exists() else [
        dict(name='sql-rp-20261209-upgrade-p1-rtx4', arm='same-plan-1p0', instance='ml.g7e.4xlarge', gpus=1),
        dict(name='sql-rp-20261209-upgrade-p2-rtx12', arm='same-plan-2p0', instance='ml.g7e.12xlarge', gpus=2)]
    for job in jobs:
        job.update(prefix=PREFIX + '/upgrades/' + job['name'],
                   backend=job.get('backend', 'vllm'), migration=False, is_upgrade=True)
        job['checkpoint_prefix'] = job['prefix'] + '/checkpoints/'
    trust = aws('iam', 'get-role', '--role-name', ROLE)['Role']['AssumeRolePolicyDocument']
    policy = aws('iam', 'get-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess')['PolicyDocument']
    condition = trust['Statement'][0]['Condition']['ArnLike']
    arns = condition['aws:SourceArn']
    arns = arns if isinstance(arns, list) else [arns]
    live = {j['TrainingJobName'] for j in aws('sagemaker', 'list-training-jobs', '--name-contains', 'sql-')['TrainingJobSummaries']
            if j['TrainingJobStatus'] in ('InProgress', 'Stopping')}
    # Retired exact ARNs no longer need to assume this role. Keep the trust
    # below its size limit instead of widening it to a wildcard.
    arns = [arn for arn in arns if arn.rsplit('/', 1)[-1] in live]
    condition['aws:SourceArn'] = list(dict.fromkeys(arns + [f'arn:aws:sagemaker:{REGION}:{ACCOUNT}:training-job/' + j['name']
        for j in jobs if not j.get('failed')]))
    for statement in policy['Statement']:
        if 'logs:CreateLogStream' in statement['Action']:
            resources = statement['Resource']
            resources = resources if isinstance(resources, list) else [resources]
            statement['Resource'] = list(dict.fromkeys(resources + [f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs:log-stream:{j["name"]}/*' for j in jobs]))
    findings = aws('accessanalyzer', 'validate-policy', '--policy-type', 'IDENTITY_POLICY', '--policy-document', json.dumps(policy))['findings']
    if any(f['findingType'] in ('ERROR', 'SECURITY_WARNING') for f in findings):
        raise ValueError('Policy failed validation')
    aws('iam', 'update-assume-role-policy', '--role-name', ROLE, '--policy-document', json.dumps(trust))
    aws('iam', 'put-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess', '--policy-document', json.dumps(policy))
    for job in jobs:
        aws('s3', 'sync', str(source), f's3://{BUCKET}/{job["prefix"]}/input/source/', '--only-show-errors', parse=False)
        request = json.loads((EXPERIMENT / 'training_job.json').read_text())
        request['TrainingJobName'] = job['name']
        request['ResourceConfig']['InstanceType'] = job['instance']
        request['Environment'].update(REWARD_PILOT_ARMS=job['arm'], REWARD_PILOT_GPUS=str(job['gpus']),
            REWARD_PILOT_BACKEND=job['backend'], REWARD_PILOT_GENERATION_BATCH='4',
            REWARD_PILOT_RESUME_CONTROL=job['prefix'] + '/resume.json', REWARD_PILOT_BUCKET=BUCKET)
        request['CheckpointConfig']['S3Uri'] = f's3://{BUCKET}/{job["checkpoint_prefix"]}'
        request['OutputDataConfig']['S3OutputPath'] = f's3://{BUCKET}/{job["prefix"]}/output/'
        for channel in request['InputDataConfig']:
            if channel['ChannelName'] == 'source':
                channel['DataSource']['S3DataSource']['S3Uri'] = f's3://{BUCKET}/{job["prefix"]}/input/source/'
        if not job.get('submitted'):
            for attempt in range(60):
                try:
                    aws('sagemaker', 'create-training-job', '--cli-input-json', json.dumps(request))
                    break
                except subprocess.CalledProcessError as error:
                    message = error.stderr.lower()
                    role_propagation = 'role' in message and 'assum' in message and attempt < 12
                    quota_release = 'resourcelimitexceeded' in message
                    if attempt == 59 or not (role_propagation or quota_release):
                        raise
                    time.sleep(5)
            job['submitted'] = True
            (EXPERIMENT / (job['name'] + '.job.json')).write_text(json.dumps(request, indent=2))
            save(jobs)
            print('UPGRADE_QUEUED ' + json.dumps(job), flush=True)
    while True:
        state = json.loads(STATE.read_text())
        settled = 0
        for job in jobs:
            if job.get('activated') or job.get('failed'):
                settled += 1
                continue
            arm = job['arm']
            if any(other.get('activated') and other['arm'] == arm and other['name'] != job['name'] for other in jobs):
                stop(job['name'])
                job['failed'] = 'Another faster worker already owns this arm'
                continue
            if arm in state.get('completed', {}) or arm in state.get('external_workers', {}):
                stop(job['name'])
                job['failed'] = 'Arm completed or claimed by Colab'
                continue
            result = aws('sagemaker', 'describe-training-job', '--training-job-name', job['name'])
            if result['TrainingJobStatus'] in ('Failed', 'Stopped'):
                job['failed'] = result.get('FailureReason', result['TrainingJobStatus'])
                continue
            if result['SecondaryStatus'] not in ('Downloading', 'Training'):
                continue
            selected = state.get('selected', {}).get(arm)
            current = next((j for j in state['jobs'] if j['name'] == selected), None)
            if (current is None or current['name'] == job['name']) and job.get('source_override'):
                current = dict(name=job['source_worker_override'],
                    checkpoint_prefix=job['source_override'], gpus=1)
            if not current or current['name'] == job['name']:
                continue
            if not job.get('manifest'):
                manifest = snapshot(job, current['checkpoint_prefix'] + arm + '/', arm)
                if manifest is None:
                    manifest = dict(arm=arm, step=0, files=[], source=current['name'], source_world_size=current['gpus'])
                    path = WORK / (job['name'] + '.resume.json')
                    path.write_text(json.dumps(manifest))
                    aws('s3', 'cp', str(path), f's3://{BUCKET}/{job["prefix"]}/resume.json', '--only-show-errors', parse=False)
                job['manifest'] = manifest
                job['source_worker'] = current['name']
                save(jobs)
            if objects(job['prefix'] + '/resume.json.loaded'):
                stop(job['source_worker'])
                job['activated'] = True
                print('UPGRADE_ACTIVATED ' + json.dumps(dict(arm=arm, job=job['name'], step=job['manifest']['step'])), flush=True)
        save(jobs)
        if settled == len(jobs):
            return
        time.sleep(30)


if __name__ == '__main__':
    main()
