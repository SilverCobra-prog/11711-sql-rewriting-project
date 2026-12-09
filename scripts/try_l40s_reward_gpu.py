"""Try the permitted four-L40S shape without changing model precision or batch."""
import json
import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from launch_reward_penalty_pilot import aws, ROLE, REGION, ACCOUNT, BUCKET, PREFIX, WORK, EXPERIMENT, package, payload_bytes

NAME = 'sql-reward-penalty-pilot-20261208-l40s4'
ATTEMPT = PREFIX + '/attempts/l40s4-transformers'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shape', choices=['four', 'single8', 'single4', 'rtx2'], default='four')
    args = parser.parse_args()
    global NAME, ATTEMPT
    instance, gpu_count = 'ml.g6e.12xlarge', 4
    backend = 'transformers'
    if args.shape == 'rtx2':
        NAME = 'sql-reward-penalty-pilot-20261208-g7e2'
        ATTEMPT = PREFIX + '/attempts/g7e2-single'
        instance, gpu_count, backend = 'ml.g7e.2xlarge', 1, 'vllm'
    elif args.shape != 'four':
        size = '8' if args.shape == 'single8' else '4'
        NAME = 'sql-reward-penalty-pilot-20261208-l40s1g6e' + size
        ATTEMPT = PREFIX + '/attempts/l40s1-g6e' + size
        instance, gpu_count = 'ml.g6e.' + size + 'xlarge', 1
    status = WORK / 'capacity_search.json'
    if status.exists() and json.loads(status.read_text()).get('status') == 'allocated':
        print('A GPU is already allocated; no L40S request needed.', flush=True)
        return
    quotas = aws('service-quotas', 'list-service-quotas', '--service-code', 'sagemaker')['Quotas']
    quota = next((q['Value'] for q in quotas if q['QuotaName'] == instance + ' for training job usage'), 0)
    if quota < 1:
        raise ValueError('No quota for ' + instance + '; no increase requested')
    source, _ = package()
    policy = aws('iam', 'get-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess')['PolicyDocument']
    trust = aws('iam', 'get-role', '--role-name', ROLE)['Role']['AssumeRolePolicyDocument']
    arn = f'arn:aws:sagemaker:{REGION}:{ACCOUNT}:training-job/{NAME}'
    condition = trust['Statement'][0]['Condition']['ArnLike']
    arns = condition['aws:SourceArn']
    arns = arns if isinstance(arns, list) else [arns]
    condition['aws:SourceArn'] = list(dict.fromkeys([*arns, arn]))
    log_arn = f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs:log-stream:{NAME}/*'
    for statement in policy['Statement']:
        if 'logs:CreateLogStream' in statement['Action']:
            resources = statement['Resource']
            resources = resources if isinstance(resources, list) else [resources]
            statement['Resource'] = list(dict.fromkeys([*resources, log_arn]))
    validated = aws('accessanalyzer', 'validate-policy', '--policy-type', 'IDENTITY_POLICY', '--policy-document', json.dumps(policy))
    if any(x['findingType'] in ('ERROR', 'SECURITY_WARNING') for x in validated['findings']):
        raise ValueError('L40S policy failed validation')
    aws('iam', 'update-assume-role-policy', '--role-name', ROLE, '--policy-document', json.dumps(trust))
    aws('iam', 'put-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess', '--policy-document', json.dumps(policy))
    aws('s3', 'sync', str(source), f's3://{BUCKET}/{ATTEMPT}/input/source/', '--only-show-errors', parse=False)
    request = json.loads((EXPERIMENT / 'training_job.json').read_text())
    request['TrainingJobName'] = NAME
    request['ResourceConfig']['InstanceType'] = instance
    request['Environment'].update(REWARD_PILOT_GPUS=str(gpu_count), REWARD_PILOT_BACKEND=backend)
    if gpu_count == 1 and backend == 'transformers':
        request['Environment']['REWARD_PILOT_GENERATION_BATCH'] = '4'
    request['CheckpointConfig']['S3Uri'] = f's3://{BUCKET}/{ATTEMPT}/checkpoints/'
    request['OutputDataConfig']['S3OutputPath'] = f's3://{BUCKET}/{ATTEMPT}/output/'
    for channel in request['InputDataConfig']:
        if channel['ChannelName'] == 'source':
            channel['DataSource']['S3DataSource']['S3Uri'] = f's3://{BUCKET}/{ATTEMPT}/input/source/'
    existing = aws('sagemaker', 'list-training-jobs', '--name-contains', NAME)['TrainingJobSummaries']
    if not any(x['TrainingJobName'] == NAME for x in existing):
        for attempt in range(6):
            try:
                aws('sagemaker', 'create-training-job', '--cli-input-json', json.dumps(request))
                break
            except subprocess.CalledProcessError as error:
                message = error.stderr.lower()
                if attempt == 5 or not ('role' in message and 'assum' in message):
                    raise
                print('Waiting for the scoped IAM trust update to propagate.', flush=True)
                time.sleep(3)
    (EXPERIMENT / (NAME + '.job.json')).write_bytes(payload_bytes(request))
    candidate = dict(name=NAME, instance=instance, gpus=gpu_count, backend=backend,
                     checkpoint_prefix=ATTEMPT + '/checkpoints/')
    if status.exists() and json.loads(status.read_text()).get('status') == 'allocated':
        aws('sagemaker', 'stop-training-job', '--training-job-name', NAME)
        print('Another GPU won concurrently; unused L40S request stopped.', flush=True)
        return
    path = WORK / 'extra_capacity_candidates.json'
    extra = json.loads(path.read_text()) if path.exists() else []
    if NAME not in {x['name'] for x in extra}:
        extra.append(candidate)
        path.write_bytes(payload_bytes(extra))
    # Replace the original three-shape watcher with one aware of all candidates.
    listing = subprocess.check_output(['ps', '-axo', 'pid=,command='], text=True)
    stopped_old = False
    for line in listing.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[1].endswith('scripts/seek_reward_pilot_capacity.py'):
            os.kill(int(parts[0]), signal.SIGTERM)
            stopped_old = True
    if stopped_old:
        log = (WORK / 'capacity-search-all.log').open('a')
        process = subprocess.Popen([sys.executable, str(Path(__file__).with_name('seek_reward_pilot_capacity.py')),
            '--watch-only', '--extra-candidates', str(path)], stdout=log, stderr=subprocess.STDOUT)
        log.close()
        print(f'Four-L40S request queued; unified watcher pid={process.pid}', flush=True)
    else:
        print(f'{gpu_count}-L40S request queued; registered with unified watcher.', flush=True)


if __name__ == '__main__':
    main()
