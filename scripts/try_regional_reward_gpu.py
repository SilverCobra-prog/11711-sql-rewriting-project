"""Try one suitable 96-GB GPU in us-east-1, preserving the controlled pilot."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from launch_reward_penalty_pilot import (
    aws, JOB, REGION, ACCOUNT, BUCKET, PREFIX, WORK, EXPERIMENT, CHANNELS, package, payload_bytes)

TARGET_REGION = 'us-east-1'
TARGET_BUCKET = 'sql-reward-pilot-617847241307-use1-20261208'
TARGET_JOB = 'sql-reward-penalty-pilot-20261208-use1-g7e8'
TARGET_ROLE = 'SqlRewriteRewardPenaltyPilotUSE120261208'


def local_winner():
    path = WORK / 'capacity_search.json'
    return path.exists() and json.loads(path.read_text()).get('status') == 'allocated'


def main():
    if local_winner():
        print('An Ohio GPU was allocated; no regional job needed.', flush=True)
        return
    if aws('sts', 'get-caller-identity')['Account'] != ACCOUNT:
        raise ValueError('Wrong account')
    quota = aws('service-quotas', 'get-service-quota', '--service-code', 'sagemaker',
                '--quota-code', 'L-64ACD16E', region=TARGET_REGION)['Quota']['Value']
    if quota < 1:
        raise ValueError('No quota for the regional single-GPU option')
    image = aws('ecr', 'describe-images', '--registry-id', '763104351884', '--repository-name', 'pytorch-training',
                '--image-ids', 'imageTag=2.9.0-gpu-py312-cu130-ubuntu22.04-sagemaker-v1.11', region=TARGET_REGION)
    digest = image['imageDetails'][0]['imageDigest']
    source, _ = package()
    try:
        aws('s3api', 'head-bucket', '--bucket', TARGET_BUCKET, '--expected-bucket-owner', ACCOUNT, region=TARGET_REGION)
    except subprocess.CalledProcessError as error:
        if not any(word in error.stderr.lower() for word in ('404', 'not found')):
            raise
        aws('s3api', 'create-bucket', '--bucket', TARGET_BUCKET, '--object-ownership', 'BucketOwnerEnforced', region=TARGET_REGION)
    aws('s3api', 'put-public-access-block', '--bucket', TARGET_BUCKET,
        '--public-access-block-configuration', json.dumps(dict(BlockPublicAcls=True, IgnorePublicAcls=True,
        BlockPublicPolicy=True, RestrictPublicBuckets=True)), region=TARGET_REGION)
    aws('s3api', 'put-bucket-encryption', '--bucket', TARGET_BUCKET,
        '--server-side-encryption-configuration', json.dumps({'Rules': [{'ApplyServerSideEncryptionByDefault':
        {'SSEAlgorithm': 'AES256'}}]}), region=TARGET_REGION)
    transfers = [('golden', ['s3', 'sync', f's3://{BUCKET}/{PREFIX}/input/golden/',
                    f's3://{TARGET_BUCKET}/{PREFIX}/input/golden/', '--source-region', REGION, '--only-show-errors']),
                 ('source', ['s3', 'sync', str(source), f's3://{TARGET_BUCKET}/{PREFIX}/input/source/', '--only-show-errors'])]
    for name, relative in CHANNELS.values():
        key = 'datasets/v1/benchmarks/' + relative
        transfers.append((name, ['s3', 'cp', f's3://{BUCKET}/{key}', f's3://{TARGET_BUCKET}/{key}',
                                 '--source-region', REGION, '--only-show-errors']))
    def transfer(item):
        name, command = item
        aws(*command, parse=False, region=TARGET_REGION)
        print('Regional input ready:', name, flush=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(transfer, transfers))
    if local_winner():
        print('An Ohio GPU won while copying data; regional training not submitted.', flush=True)
        return
    policy = json.loads((EXPERIMENT / 'execution_policy.json').read_text())
    policy = json.loads(json.dumps(policy).replace(BUCKET, TARGET_BUCKET).replace(REGION, TARGET_REGION).replace(JOB, TARGET_JOB))
    trust = json.loads((EXPERIMENT / 'execution_trust.json').read_text())
    trust = json.loads(json.dumps(trust).replace(REGION, TARGET_REGION).replace(JOB, TARGET_JOB))
    checked = aws('accessanalyzer', 'validate-policy', '--policy-type', 'IDENTITY_POLICY',
                   '--policy-document', json.dumps(policy), region=TARGET_REGION)
    if any(x['findingType'] in ('ERROR', 'SECURITY_WARNING') for x in checked['findings']):
        raise ValueError('Regional execution policy failed validation')
    roles = aws('iam', 'list-roles')['Roles']
    if not any(r['RoleName'] == TARGET_ROLE for r in roles):
        aws('iam', 'create-role', '--role-name', TARGET_ROLE, '--assume-role-policy-document', json.dumps(trust))
    aws('iam', 'put-role-policy', '--role-name', TARGET_ROLE, '--policy-name', 'RewardPilotScopedAccess', '--policy-document', json.dumps(policy))
    request = json.loads((EXPERIMENT / 'training_job.json').read_text())
    request.update(TrainingJobName=TARGET_JOB, RoleArn=f'arn:aws:iam::{ACCOUNT}:role/{TARGET_ROLE}')
    request['ResourceConfig']['InstanceType'] = 'ml.g7e.8xlarge'
    request['Environment'].update(AWS_DEFAULT_REGION=TARGET_REGION, REWARD_PILOT_GPUS='1')
    request['AlgorithmSpecification']['TrainingImage'] = f'763104351884.dkr.ecr.{TARGET_REGION}.amazonaws.com/pytorch-training@{digest}'
    for channel in request['InputDataConfig']:
        item = channel['DataSource']['S3DataSource']
        item['S3Uri'] = item['S3Uri'].replace(BUCKET, TARGET_BUCKET)
    for name in ('CheckpointConfig', 'OutputDataConfig'):
        field = 'S3Uri' if name == 'CheckpointConfig' else 'S3OutputPath'
        request[name][field] = request[name][field].replace(BUCKET, TARGET_BUCKET)
    (EXPERIMENT / 'us-east-1.job.json').write_bytes(payload_bytes(request))
    (EXPERIMENT / 'us-east-1.execution-policy.json').write_bytes(payload_bytes(policy))
    existing = aws('sagemaker', 'list-training-jobs', '--name-contains', TARGET_JOB, region=TARGET_REGION)['TrainingJobSummaries']
    if not any(r['TrainingJobName'] == TARGET_JOB for r in existing):
        aws('sagemaker', 'create-training-job', '--cli-input-json', json.dumps(request), region=TARGET_REGION)
    if local_winner():
        aws('sagemaker', 'stop-training-job', '--training-job-name', TARGET_JOB, region=TARGET_REGION)
        print('Ohio won concurrently; cancelled the unused regional request.', flush=True)
        return
    extra = [dict(name=TARGET_JOB, instance='ml.g7e.8xlarge', gpus=1, region=TARGET_REGION,
                  bucket=TARGET_BUCKET, checkpoint_prefix=PREFIX + '/checkpoints/')]
    path = WORK / 'extra_capacity_candidates.json'
    path.write_bytes(payload_bytes(extra))
    # Hand all four requests to one watcher to avoid duplicate winners.
    listing = subprocess.check_output(['ps', '-axo', 'pid=,command='], text=True)
    for line in listing.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[1].endswith('scripts/seek_reward_pilot_capacity.py'):
            os.kill(int(parts[0]), signal.SIGTERM)
    log = (WORK / 'capacity-search-regional.log').open('a')
    watcher = subprocess.Popen([sys.executable, str(Path(__file__).with_name('seek_reward_pilot_capacity.py')),
        '--watch-only', '--extra-candidates', str(path)], stdout=log, stderr=subprocess.STDOUT)
    log.close()
    print(f'Regional request submitted; unified capacity watcher pid={watcher.pid}', flush=True)


if __name__ == '__main__':
    main()
