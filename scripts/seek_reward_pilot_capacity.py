"""Race suitable SageMaker GPU shapes, keeping only the first allocated job.

All candidates run the identical three-arm BF16 pilot. One-GPU candidates use
gradient accumulation 16; the original two-GPU job uses accumulation 8. Both
retain the same global batch of 16 trajectories (four queries) per update.
No quota increases, extra epochs, or quantization changes are requested.
"""
from datetime import datetime, timezone
import argparse
import json
import os
import signal
import subprocess
import sys
import time

from launch_reward_penalty_pilot import (
    aws, JOB, ROLE, REGION, ACCOUNT, BUCKET, PREFIX, WORK, EXPERIMENT,
    package, payload_bytes)

CANDIDATES = [
    dict(name=JOB, instance='ml.g7e.12xlarge', gpus=2, checkpoint_prefix=PREFIX + '/checkpoints/'),
    dict(name='sql-reward-penalty-pilot-20261208-g7e8', instance='ml.g7e.8xlarge', gpus=1,
         attempt='g7e8-single', quota='L-64ACD16E'),
    dict(name='sql-reward-penalty-pilot-20261208-g7e4', instance='ml.g7e.4xlarge', gpus=1,
         attempt='g7e4-single', quota='L-086A0843'),
]


def describe(candidate):
    try:
        return aws('sagemaker', 'describe-training-job', '--training-job-name', candidate['name'], region=candidate.get('region', REGION))
    except subprocess.CalledProcessError as error:
        if any(message in error.stderr.lower() for message in
               ('could not find', 'does not exist', 'requested resource not found')):
            return None
        raise


def allocated(job):
    return job and job['TrainingJobStatus'] == 'InProgress' and (
        job['SecondaryStatus'] in ('Downloading', 'Training', 'Uploading') or
        job['SecondaryStatus'] == 'Starting' and job.get('TrainingStartTime') is not None)


def save(state):
    state['updated_utc'] = datetime.now(timezone.utc).isoformat()
    state['watcher_pid'] = os.getpid()
    (WORK / 'capacity_search.json').write_bytes(payload_bytes(state))


def stop_old_local_monitor():
    listing = subprocess.check_output(['ps', '-axo', 'pid=,command='], text=True)
    for line in listing.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[1].endswith('scripts/monitor_reward_penalty_pilot.py'):
            os.kill(int(parts[0]), signal.SIGTERM)


def select(winner, candidates):
    monitor = None
    stopped = []
    for candidate in candidates:
        if candidate['name'] == winner['name']:
            continue
        job = describe(candidate)
        if job and job['TrainingJobStatus'] in ('InProgress',):
            aws('sagemaker', 'stop-training-job', '--training-job-name', candidate['name'], region=candidate.get('region', REGION))
            stopped.append(candidate['name'])
    if winner['name'] != JOB:
        stop_old_local_monitor()
        log = (WORK / 'monitor-capacity.log').open('a')
        monitor = subprocess.Popen([sys.executable, str(__import__('pathlib').Path(__file__).with_name('monitor_reward_penalty_pilot.py')),
            '--job-name', winner['name'], '--checkpoint-prefix', winner['checkpoint_prefix'],
            '--region', winner.get('region', REGION), '--bucket', winner.get('bucket', BUCKET)],
            stdout=log, stderr=subprocess.STDOUT)
        log.close()
        winner['monitor_pid'] = monitor.pid
    result = dict(status='allocated', winner=winner, cancelled_jobs=stopped,
                  effective_batch_trajectories=16, unchanged_queries_and_reward_arms=True)
    save(result)
    (EXPERIMENT / 'active_job.json').write_bytes(payload_bytes(result))
    print(json.dumps(result, indent=2), flush=True)
    if monitor is not None:
        # Keep the supervising exec session alive for the result monitor.
        code = monitor.wait()
        if code:
            raise RuntimeError(f'Pilot result monitor exited with status {code}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--watch-only', action='store_true')
    parser.add_argument('--extra-candidates')
    args = parser.parse_args()
    if args.extra_candidates:
        CANDIDATES.extend(json.loads(__import__('pathlib').Path(args.extra_candidates).read_text()))
    if args.watch_only:
        return watch([c for c in CANDIDATES if describe(c) is not None], [])
    original = describe(CANDIDATES[0])
    if allocated(original):
        return select(CANDIDATES[0], [CANDIDATES[0]])
    # Preserve the original submitted source receipt before building alternatives.
    import shutil
    original_receipt = EXPERIMENT / 'source_receipt-v1.json'
    if not original_receipt.exists():
        shutil.copy2(EXPERIMENT / 'source_receipt.json', original_receipt)
    source, _ = package()
    trust = json.loads((EXPERIMENT / 'execution_trust.json').read_text())
    trust['Statement'][0]['Condition']['ArnLike']['aws:SourceArn'] = [
        f'arn:aws:sagemaker:{REGION}:{ACCOUNT}:training-job/{c["name"]}' for c in CANDIDATES]
    policy = json.loads((EXPERIMENT / 'execution_policy.json').read_text())
    for statement in policy['Statement']:
        if 'logs:CreateLogStream' in statement['Action']:
            statement['Resource'] = [f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs:log-stream:{c["name"]}/*'
                                     for c in CANDIDATES]
    checked = aws('accessanalyzer', 'validate-policy', '--policy-type', 'IDENTITY_POLICY', '--policy-document', json.dumps(policy))
    if any(f['findingType'] in ('ERROR', 'SECURITY_WARNING') for f in checked['findings']):
        raise ValueError('Alternative job policy failed validation')
    (EXPERIMENT / 'capacity_execution_policy.json').write_bytes(payload_bytes(policy))
    (EXPERIMENT / 'capacity_execution_trust.json').write_bytes(payload_bytes(trust))
    aws('iam', 'update-assume-role-policy', '--role-name', ROLE, '--policy-document', json.dumps(trust))
    aws('iam', 'put-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess', '--policy-document', json.dumps(policy))
    submitted = [CANDIDATES[0]]
    errors = []
    for candidate in CANDIDATES[1:]:
        if any(allocated(describe(c)) for c in submitted):
            break
        quota = aws('service-quotas', 'get-service-quota', '--service-code', 'sagemaker', '--quota-code', candidate['quota'])['Quota']['Value']
        if quota < 1:
            errors.append(dict(job=candidate['name'], error='No training quota; skipped'))
            continue
        attempt = PREFIX + '/attempts/' + candidate['attempt']
        candidate['checkpoint_prefix'] = attempt + '/checkpoints/'
        if describe(candidate) is None:
            aws('s3', 'sync', str(source), f's3://{BUCKET}/{attempt}/input/source/', '--only-show-errors', parse=False)
            request = json.loads((EXPERIMENT / 'training_job.json').read_text())
            request['TrainingJobName'] = candidate['name']
            request['ResourceConfig']['InstanceType'] = candidate['instance']
            request['Environment']['REWARD_PILOT_GPUS'] = str(candidate['gpus'])
            request['CheckpointConfig']['S3Uri'] = f's3://{BUCKET}/{candidate["checkpoint_prefix"]}'
            request['OutputDataConfig']['S3OutputPath'] = f's3://{BUCKET}/{attempt}/output/'
            for channel in request['InputDataConfig']:
                if channel['ChannelName'] == 'source':
                    channel['DataSource']['S3DataSource']['S3Uri'] = f's3://{BUCKET}/{attempt}/input/source/'
            (EXPERIMENT / (candidate['attempt'] + '.job.json')).write_bytes(payload_bytes(request))
            try:
                aws('sagemaker', 'create-training-job', '--cli-input-json', json.dumps(request))
            except subprocess.CalledProcessError as error:
                errors.append(dict(job=candidate['name'], error=error.stderr))
                continue
        submitted.append(candidate)
        print('Capacity candidate queued:', candidate['name'], candidate['instance'], flush=True)
        save(dict(status='searching', candidates=submitted, errors=errors))
    return watch(submitted, errors)


def watch(submitted, errors):
    while True:
        extra_path = WORK / 'extra_capacity_candidates.json'
        if extra_path.exists():
            existing = {c['name'] for c in submitted}
            submitted.extend(c for c in json.loads(extra_path.read_text()) if c['name'] not in existing)
        states = []
        for candidate in submitted:
            job = describe(candidate)
            states.append(dict(name=candidate['name'], status=job['TrainingJobStatus'], secondary=job['SecondaryStatus']))
            if allocated(job):
                return select(candidate, submitted)
        save(dict(status='searching', candidates=submitted, states=states, errors=errors))
        if not any(s['status'] == 'InProgress' for s in states):
            raise RuntimeError('No capacity candidate remains active; inspect saved failure reasons')
        time.sleep(5)


if __name__ == '__main__':
    main()
