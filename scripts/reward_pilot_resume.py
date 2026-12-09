"""Restore a verified optimizer checkpoint on a replacement SageMaker worker."""
import json
import os
from pathlib import Path
import time


def trim_history(run_dir, step, world_size=1):
    """Discard journals from unfinished updates after the saved checkpoint."""
    root = Path(run_dir)
    log = root / 'training_log.jsonl'
    if log.exists():
        rows = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
        log.write_text(''.join(json.dumps(row) + '\n' for row in rows if row['step'] <= step))
    for journal in root.glob('final_rewards_rank*.jsonl'):
        rows = journal.read_text().splitlines()
        limit = step * 16 // world_size
        if len(rows) < limit:
            raise ValueError('Incomplete reward history before saved optimizer checkpoint')
        journal.write_text('\n'.join(rows[:limit]) + '\n')


def restore(run_dir, arm):
    key = os.environ.get('REWARD_PILOT_RESUME_CONTROL')
    if not key:
        return None
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError
    client = boto3.client('s3', region_name='us-east-2', config=Config(
        retries={'mode': 'standard', 'total_max_attempts': 6},
        connect_timeout=15, read_timeout=60, user_agent_appid='AWSSkill-SageMaker'))
    bucket = os.environ['REWARD_PILOT_BUCKET']
    deadline = time.monotonic() + 3600
    while True:
        try:
            response = client.get_object(Bucket=bucket, Key=key)
            with response['Body'] as body:
                manifest = json.load(body)
            break
        except ClientError as error:
            if error.response['Error']['Code'] != 'NoSuchKey' or time.monotonic() >= deadline:
                raise
            time.sleep(15)
    if manifest['arm'] != arm:
        raise ValueError('Resume arm does not match assigned penalty')
    if manifest['step'] == 0:
        if manifest['files']:
            raise ValueError('Fresh-base handoff cannot contain checkpoint weights')
        client.put_object(Bucket=bucket, Key=key + '.loaded', Body=json.dumps(manifest).encode())
        print('PILOT_RESUME_READY fresh base; source had no completed updates', flush=True)
        return None
    target = Path(run_dir) / 'checkpoints' / f"checkpoint-{manifest['step']}"
    target.mkdir(parents=True, exist_ok=True)
    for item in manifest['files']:
        relative = Path(item['relative'])
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('Invalid checkpoint filename')
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        client.download_file(bucket, item['key'], str(path))
        if path.stat().st_size != item['bytes']:
            raise ValueError('Incomplete checkpoint transfer')
    state = json.loads((target / 'trainer_state.json').read_text())
    prompts = json.loads((target / 'completed_queries.json').read_text())
    if state['global_step'] != manifest['step'] or prompts['optimizer_step'] != manifest['step']:
        raise ValueError('Resume step metadata mismatch')
    expected = {'same-plan-0p5': -0.5, 'same-plan-1p0': -1., 'same-plan-2p0': -2.}[arm]
    if prompts['same_plan_reward'] != expected:
        raise ValueError('Resume checkpoint reward mismatch')
    # Preserve the diagnostic history, separately from the resume checkpoint.
    for item in manifest.get('history', []):
        client.download_file(bucket, item['key'], str(Path(run_dir) / item['relative']))
    trim_history(run_dir, manifest['step'], manifest['source_world_size'])
    marker = dict(arm=arm, step=manifest['step'], source=manifest['source'],
                  checkpoint=str(target), source_world_size=manifest['source_world_size'])
    (Path(run_dir) / 'migration_loaded.json').write_text(json.dumps(marker, indent=2))
    client.put_object(Bucket=bucket, Key=key + '.loaded', Body=json.dumps(marker).encode())
    print('PILOT_RESUME_READY ' + json.dumps(marker), flush=True)
    return target
