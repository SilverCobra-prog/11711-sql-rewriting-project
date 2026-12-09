"""Replace the two not-yet-updated L40S jobs with bounded-memory rollouts."""
import json
import subprocess
import time
from launch_reward_penalty_pilot import aws, ACCOUNT, BUCKET, REGION, ROLE, WORK, EXPERIMENT, package
from parallel_reward_penalty_pilot import STATE, save, snapshot, stop, monitor


def main():
    state = json.loads(STATE.read_text())
    source, _ = package()
    replacements = []
    for arm in ['same-plan-1p0', 'same-plan-2p0']:
        old = next(j for j in state['jobs'] if j['name'] == state['selected'][arm])
        if old['name'].endswith('-m1'):
            continue
        job = {k: old[k] for k in ['arm', 'instance', 'gpus', 'backend', 'migration']}
        job.update(name=old['name'] + '-m1', prefix=old['prefix'] + '-m1')
        job['checkpoint_prefix'] = job['prefix'] + '/checkpoints/'
        receipt = snapshot(job, old['checkpoint_prefix'] + arm + '/', arm)
        job['resume'] = receipt
        stop(old['name'])
        state['selected'].pop(arm)
        replacements.append((old, job))
    trust = aws('iam', 'get-role', '--role-name', ROLE)['Role']['AssumeRolePolicyDocument']
    policy = aws('iam', 'get-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess')['PolicyDocument']
    condition = trust['Statement'][0]['Condition']['ArnLike']
    arns = condition['aws:SourceArn']
    arns = arns if isinstance(arns, list) else [arns]
    condition['aws:SourceArn'] = list(dict.fromkeys(arns + [f'arn:aws:sagemaker:{REGION}:{ACCOUNT}:training-job/' + j['name'] for _, j in replacements]))
    for statement in policy['Statement']:
        if 'logs:CreateLogStream' in statement['Action']:
            resources = statement['Resource']
            resources = resources if isinstance(resources, list) else [resources]
            statement['Resource'] = list(dict.fromkeys(resources + [f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs:log-stream:{j["name"]}/*' for _, j in replacements]))
    findings = aws('accessanalyzer', 'validate-policy', '--policy-type', 'IDENTITY_POLICY', '--policy-document', json.dumps(policy))['findings']
    if any(f['findingType'] in ('ERROR', 'SECURITY_WARNING') for f in findings):
        raise ValueError('Policy failed validation')
    aws('iam', 'update-assume-role-policy', '--role-name', ROLE, '--policy-document', json.dumps(trust))
    aws('iam', 'put-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess', '--policy-document', json.dumps(policy))
    for old, job in replacements:
        aws('s3', 'sync', str(source), f's3://{BUCKET}/{job["prefix"]}/input/source/', '--only-show-errors', parse=False)
        while aws('sagemaker', 'describe-training-job', '--training-job-name', old['name'])['TrainingJobStatus'] in ('InProgress', 'Stopping'):
            time.sleep(5)
        request = json.loads((EXPERIMENT / (old['name'] + '.job.json')).read_text())
        request['TrainingJobName'] = job['name']
        request['CheckpointConfig']['S3Uri'] = f's3://{BUCKET}/{job["checkpoint_prefix"]}'
        request['OutputDataConfig']['S3OutputPath'] = f's3://{BUCKET}/{job["prefix"]}/output/'
        for channel in request['InputDataConfig']:
            if channel['ChannelName'] == 'source':
                channel['DataSource']['S3DataSource']['S3Uri'] = f's3://{BUCKET}/{job["prefix"]}/input/source/'
        if job['resume']:
            request['Environment'].update(REWARD_PILOT_RESUME_CONTROL=job['prefix'] + '/resume.json', REWARD_PILOT_BUCKET=BUCKET)
        for attempt in range(6):
            try:
                aws('sagemaker', 'create-training-job', '--cli-input-json', json.dumps(request))
                break
            except subprocess.CalledProcessError as error:
                if attempt == 5 or not ('role' in error.stderr.lower() and 'assum' in error.stderr.lower()):
                    raise
                time.sleep(3)
        (EXPERIMENT / (job['name'] + '.job.json')).write_text(json.dumps(request, indent=2))
        state['jobs'].append(job)
        save(state)
        print('MEMORY_FIX_JOB_SUBMITTED ' + json.dumps(job), flush=True)
    monitor(state)


if __name__ == '__main__':
    main()
