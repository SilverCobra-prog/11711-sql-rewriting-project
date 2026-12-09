"""Monitor this SageMaker pilot; download and validate results after completion."""
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import time

from launch_reward_penalty_pilot import aws, JOB, WORK, EXPERIMENT, BUCKET, PREFIX, REGION


def save(name, value):
    (WORK / name).write_text(json.dumps(value, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job-name', default=JOB)
    parser.add_argument('--checkpoint-prefix', default=PREFIX + '/checkpoints/')
    parser.add_argument('--region', default=REGION)
    parser.add_argument('--bucket', default=BUCKET)
    args = parser.parse_args()
    job_name = args.job_name
    print(f'Monitoring {job_name} once per minute; no additional compute is launched.', flush=True)
    previous = None
    while True:
        try:
            job = aws('sagemaker', 'describe-training-job', '--training-job-name', job_name, region=args.region)
        except subprocess.CalledProcessError as error:
            save('monitor_error.json', dict(error=error.stderr, updated_utc=datetime.now(timezone.utc).isoformat()))
            raise
        status = dict(job_name=job_name, region=args.region, bucket=args.bucket,
            status=job['TrainingJobStatus'], secondary=job['SecondaryStatus'],
            updated_utc=datetime.now(timezone.utc).isoformat(), failure_reason=job.get('FailureReason'),
            training_seconds=job.get('TrainingTimeInSeconds'), billable_seconds=job.get('BillableTimeInSeconds'),
            completed_queries_by_arm={})
        objects = aws('s3api', 'list-objects-v2', '--bucket', args.bucket, '--prefix', args.checkpoint_prefix, region=args.region)
        for obj in objects.get('Contents', []):
            key = obj['Key']
            if key.endswith('/completed_queries.json'):
                components = key.split('/')
                arm = next((part for part in components if part.startswith('same-plan-')), None)
                if arm:
                    # completed_queries.json is written after a successful optimizer step.
                    step = int(components[-2].removeprefix('checkpoint-'))
                    status['completed_queries_by_arm'][arm] = max(status['completed_queries_by_arm'].get(arm, 0), step * 4)
        save('aws_status.json', status)
        state = (status['status'], status['secondary'], json.dumps(status['completed_queries_by_arm'], sort_keys=True))
        if state != previous:
            print(json.dumps(status), flush=True)
            previous = state
        if status['status'] in ('Failed', 'Stopped'):
            save('terminal_job.json', job)
            print('Pilot did not complete; inspect failure reason and saved checkpoints.', flush=True)
            return
        if status['status'] == 'Completed':
            save('terminal_job.json', job)
            artifact = WORK / 'model.tar.gz'
            aws('s3', 'cp', job['ModelArtifacts']['S3ModelArtifacts'], str(artifact), '--only-show-errors', parse=False, region=args.region)
            destination = WORK / 'downloaded'
            destination.mkdir(exist_ok=True)
            with tarfile.open(artifact) as tar:
                tar.extractall(destination, filter='data')
            metrics = json.loads((destination / 'pilot_metrics.json').read_text())
            if not metrics['complete'] or len(metrics['arms']) != 3 or any(
                    arm['steps'] != 25 or arm['training_queries'] != 100 for arm in metrics['arms']):
                raise ValueError('AWS job completed but experiment coverage is incomplete')
            for name in ('pilot_metrics.json', 'REWARD_PENALTY_PILOT.md'):
                shutil.copy2(destination / name, EXPERIMENT / name)
            save('download_complete.json', dict(completed_utc=datetime.now(timezone.utc).isoformat(),
                model_artifact=job['ModelArtifacts']['S3ModelArtifacts'], arms=3, steps_per_arm=25,
                results=str(destination)))
            print('All three completed pilot results and adapters downloaded and validated.', flush=True)
            return
        time.sleep(60)


if __name__ == '__main__':
    main()
