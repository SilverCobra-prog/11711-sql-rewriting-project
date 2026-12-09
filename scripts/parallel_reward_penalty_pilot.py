"""Allocate independent AWS penalty workers and preserve a faster-worker migration.

Only this pilot's jobs are managed. Queued alternatives are canceled after an
arm has a worker. Checkpoint185 and every other experiment are untouched.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import time

from launch_reward_penalty_pilot import aws, ACCOUNT, BUCKET, REGION, ROLE, PREFIX, WORK, EXPERIMENT, package
from report_reward_penalty_pilot import report

ORIGINAL = 'sql-reward-penalty-pilot-20261208-l40s1g6e8'
ORIGINAL_PREFIX = PREFIX + '/attempts/l40s1-g6e8/checkpoints/'
ARMS = ['same-plan-0p5', 'same-plan-1p0', 'same-plan-2p0']
STATE = WORK / 'parallel_state.json'
OUT = WORK / 'parallel_results'


def save(state):
    state['updated_utc'] = datetime.now(timezone.utc).isoformat()
    temp = STATE.with_suffix('.tmp')
    temp.write_text(json.dumps(state, indent=2) + '\n')
    temp.replace(STATE)


def objects(prefix):
    return aws('s3api', 'list-objects-v2', '--bucket', BUCKET, '--prefix', prefix).get('Contents', [])


def stop(name):
    job = aws('sagemaker', 'describe-training-job', '--training-job-name', name)
    if job['TrainingJobStatus'] == 'InProgress':
        try:
            aws('sagemaker', 'stop-training-job', '--training-job-name', name)
        except subprocess.CalledProcessError:
            # Multiple pilot supervisors may discover the same handoff.
            status = aws('sagemaker', 'describe-training-job', '--training-job-name', name)['TrainingJobStatus']
            if status == 'InProgress':
                raise
        print('Stopped unused or superseded pilot worker ' + name, flush=True)


def launch(state):
    source, _ = package()
    # One candidate per shape, respecting independent per-instance-type quotas.
    shapes = [
        ('migrate-rtx8', ARMS[0], 'ml.g7e.8xlarge', 1, 'vllm'),
        ('p1-rtx12', ARMS[1], 'ml.g7e.12xlarge', 2, 'vllm'),
        ('p2-rtx4', ARMS[2], 'ml.g7e.4xlarge', 1, 'vllm'),
        ('p1-l40s12', ARMS[1], 'ml.g6e.12xlarge', 4, 'transformers'),
        ('p2-l40s4', ARMS[2], 'ml.g6e.4xlarge', 1, 'transformers'),
        ('p1-l40s2', ARMS[1], 'ml.g6e.2xlarge', 1, 'transformers'),
        ('migrate-rtx2', ARMS[0], 'ml.g7e.2xlarge', 1, 'vllm'),
    ]
    quotas = aws('service-quotas', 'list-service-quotas', '--service-code', 'sagemaker')['Quotas']
    jobs = []
    for suffix, arm, shape, count, backend in shapes:
        if not any(q['QuotaName'] == shape + ' for training job usage' and q['Value'] >= 1 for q in quotas):
            continue
        name = 'sql-rp-20261209-' + suffix
        prefix = PREFIX + '/parallel/' + suffix
        jobs.append(dict(name=name, arm=arm, instance=shape, gpus=count, backend=backend,
                         prefix=prefix, checkpoint_prefix=prefix + '/checkpoints/', migration=arm == ARMS[0]))
    policy = aws('iam', 'get-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess')['PolicyDocument']
    trust = aws('iam', 'get-role', '--role-name', ROLE)['Role']['AssumeRolePolicyDocument']
    condition = trust['Statement'][0]['Condition']['ArnLike']
    arns = condition['aws:SourceArn']
    arns = arns if isinstance(arns, list) else [arns]
    condition['aws:SourceArn'] = list(dict.fromkeys(arns + [
        f'arn:aws:sagemaker:{REGION}:{ACCOUNT}:training-job/' + job['name'] for job in jobs]))
    for statement in policy['Statement']:
        if 'logs:CreateLogStream' in statement['Action']:
            resources = statement['Resource']
            resources = resources if isinstance(resources, list) else [resources]
            statement['Resource'] = list(dict.fromkeys(resources + [
                f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs:log-stream:{job["name"]}/*' for job in jobs]))
    findings = aws('accessanalyzer', 'validate-policy', '--policy-type', 'IDENTITY_POLICY', '--policy-document', json.dumps(policy))['findings']
    if any(f['findingType'] in ('ERROR', 'SECURITY_WARNING') for f in findings):
        raise ValueError('Scoped parallel-worker policy failed validation')
    aws('iam', 'update-assume-role-policy', '--role-name', ROLE, '--policy-document', json.dumps(trust))
    aws('iam', 'put-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess', '--policy-document', json.dumps(policy))
    state['jobs'] = jobs
    save(state)
    for job in jobs:
        aws('s3', 'sync', str(source), f's3://{BUCKET}/{job["prefix"]}/input/source/', '--only-show-errors', parse=False)
        request = json.loads((EXPERIMENT / 'training_job.json').read_text())
        request['TrainingJobName'] = job['name']
        request['ResourceConfig']['InstanceType'] = job['instance']
        request['Environment'].update(REWARD_PILOT_GPUS=str(job['gpus']), REWARD_PILOT_BACKEND=job['backend'],
            REWARD_PILOT_ARMS=job['arm'], REWARD_PILOT_GENERATION_BATCH='4')
        if job['migration']:
            request['Environment'].update(REWARD_PILOT_RESUME_CONTROL=job['prefix'] + '/resume.json', REWARD_PILOT_BUCKET=BUCKET)
        request['CheckpointConfig']['S3Uri'] = f's3://{BUCKET}/{job["checkpoint_prefix"]}'
        request['OutputDataConfig']['S3OutputPath'] = f's3://{BUCKET}/{job["prefix"]}/output/'
        for channel in request['InputDataConfig']:
            if channel['ChannelName'] == 'source':
                channel['DataSource']['S3DataSource']['S3Uri'] = f's3://{BUCKET}/{job["prefix"]}/input/source/'
        (EXPERIMENT / (job['name'] + '.job.json')).write_text(json.dumps(request, indent=2))
        existing = aws('sagemaker', 'list-training-jobs', '--name-contains', job['name'])['TrainingJobSummaries']
        if not any(x['TrainingJobName'] == job['name'] for x in existing):
            for attempt in range(6):
                try:
                    aws('sagemaker', 'create-training-job', '--cli-input-json', json.dumps(request))
                    break
                except subprocess.CalledProcessError as error:
                    if attempt == 5 or not ('role' in error.stderr.lower() and 'assum' in error.stderr.lower()):
                        raise
                    time.sleep(3)
        job['submitted'] = True
        save(state)
        print('Submitted ' + json.dumps(job), flush=True)


def snapshot(job, source_prefix=None, arm=ARMS[0]):
    prefix = source_prefix or ORIGINAL_PREFIX + arm + '/'
    listing = objects(prefix + 'checkpoints/')
    steps = sorted({int(x['Key'].split('/checkpoint-')[1].split('/')[0]) for x in listing
                    if x['Key'].endswith('/completed_queries.json')}, reverse=True)
    required = {'adapter_config.json', 'adapter_model.safetensors', 'optimizer.pt',
                'scheduler.pt', 'trainer_state.json', 'completed_queries.json'}
    for step in steps:
        checkpoint_prefix = prefix + f'checkpoints/checkpoint-{step}/'
        files = [x for x in listing if x['Key'].startswith(checkpoint_prefix)]
        names = {x['Key'][len(checkpoint_prefix):] for x in files}
        rng_names = {name for name in names if name.startswith('rng_state') and name.endswith('.pth')}
        if not required <= names or not rng_names:
            continue
        target_name = job['prefix'].rstrip('/').rsplit('/', 1)[-1]
        dest = PREFIX + f'/migration-snapshots/{arm}/{target_name}/step-{step}/'
        aws('s3', 'cp', f's3://{BUCKET}/{checkpoint_prefix}', f's3://{BUCKET}/{dest}',
            '--recursive', '--only-show-errors', parse=False)
        copied = objects(dest)
        if {x['Key'][len(dest):]: x['Size'] for x in copied} != {x['Key'][len(checkpoint_prefix):]: x['Size'] for x in files}:
            raise ValueError('Checkpoint snapshot failed size/file verification')
        history = [x for x in objects(prefix) if x['Key'][len(prefix):] == 'training_log.jsonl' or
                   (x['Key'][len(prefix):].startswith('final_rewards_rank') and x['Key'].endswith('.jsonl'))]
        manifest = dict(arm=arm, step=step, source=checkpoint_prefix, source_world_size=len(rng_names),
            files=[dict(key=x['Key'], relative=x['Key'][len(dest):], bytes=x['Size']) for x in copied],
            history=[dict(key=x['Key'], relative=x['Key'][len(prefix):]) for x in history])
        path = WORK / 'migration_manifest.json'
        path.write_text(json.dumps(manifest, indent=2))
        aws('s3', 'cp', str(path), f's3://{BUCKET}/{job["prefix"]}/resume.json', '--only-show-errors', parse=False)
        return manifest
    return None


def collect(job, arm):
    prefix = job['checkpoint_prefix'] + arm + '/'
    listing = objects(prefix)
    names = {x['Key'][len(prefix):] for x in listing}
    if not {'grpo_training.json', 'adapter/adapter_model.safetensors', 'adapter/adapter_config.json'} <= names:
        return False
    dest = OUT / arm
    dest.mkdir(parents=True, exist_ok=True)
    aws('s3', 'sync', f's3://{BUCKET}/{prefix}', str(dest), '--exclude', 'checkpoints/*', '--only-show-errors', parse=False)
    receipt = json.loads((dest / 'grpo_training.json').read_text())
    if receipt['optimizer_steps'] != 25 or receipt['golden_queries'] != 100:
        raise ValueError('Incomplete arm receipt')
    if -(receipt['reward_settings']['same_plan_penalty']) != {ARMS[0]: -.5, ARMS[1]: -1., ARMS[2]: -2.}[arm]:
        raise ValueError('Penalty receipt mismatch')
    if (dest / 'adapter/adapter_model.safetensors').stat().st_size < 1000000:
        raise ValueError('Incomplete adapter weights')
    if job.get('provider') == 'colab':
        journal = dest / 'final_rewards_rank0.jsonl'
        lines = journal.read_text().splitlines()
        if len(lines) > 400:
            # Legacy source logs may include rollouts from the interrupted update.
            # Keep only saved pre-resume updates plus the new completed updates.
            shutil.copy2(journal, journal.with_suffix('.jsonl.raw'))
            resume_step = job.get('resume_step', 0)
            before = resume_step * 16
            after = (25 - resume_step) * 16
            journal.write_text('\n'.join(lines[:before] + lines[-after:]) + '\n')
            (dest / 'journal_recovery.json').write_text(json.dumps(dict(
                original_rows=len(lines), retained_rows=400, resume_step=resume_step,
                removed_scope='discarded restart or unfinished update after source checkpoint'), indent=2))
    return True


def monitor(state):
    original = dict(name=ORIGINAL, arm=ARMS[0], checkpoint_prefix=ORIGINAL_PREFIX)
    errors = 0
    while True:
        try:
            upgrades_path = WORK / 'upgrade_workers.json'
            upgrades = json.loads(upgrades_path.read_text()) if upgrades_path.exists() else []
            not_submitted = {job['name'] for job in upgrades if not job.get('submitted')}
            state['jobs'] = [job for job in state['jobs'] if job['name'] not in not_submitted]
            for upgraded in upgrades:
                if not upgraded.get('submitted'):
                    continue
                if upgraded['name'] not in {j['name'] for j in state['jobs']}:
                    state['jobs'].append(upgraded)
                else:
                    next(j for j in state['jobs'] if j['name'] == upgraded['name']).update(upgraded)
                if upgraded.get('activated'):
                    state.setdefault('selected', {})[upgraded['arm']] = upgraded['name']
                elif state.get('selected', {}).get(upgraded['arm']) == upgraded['name']:
                    state['selected'].pop(upgraded['arm'])
            state['original_status'] = aws('sagemaker', 'describe-training-job', '--training-job-name', ORIGINAL)['TrainingJobStatus']
            external = {}
            for registration_path in WORK.glob('reward-penalty-*.json'):
                registration = json.loads(registration_path.read_text())
                if registration.get('provider') != 'colab':
                    continue
                arm = registration['arm']
                markers = objects(registration['checkpoint_prefix'] + arm + '/checkpoints/')
                steps = [int(x['Key'].split('/checkpoint-')[1].split('/')[0]) for x in markers
                         if x['Key'].endswith('/completed_queries.json')]
                if steps and max(steps) > registration.get('resume_step', 0):
                    external[arm] = registration
                    state.setdefault('external_workers', {})[arm] = registration
                    if arm == ARMS[0]:
                        stop(ORIGINAL)
            for job in state['jobs']:
                result = aws('sagemaker', 'describe-training-job', '--training-job-name', job['name'])
                job.update(status=result['TrainingJobStatus'], secondary=result['SecondaryStatus'], failure=result.get('FailureReason'))
            for arm in ARMS:
                candidates = [j for j in state['jobs'] if j['arm'] == arm]
                selected_name = state.setdefault('selected', {}).get(arm)
                selected = next((j for j in candidates if j['name'] == selected_name), None)
                if arm in external:
                    for candidate in candidates:
                        stop(candidate['name'])
                    if arm not in state.setdefault('completed', {}) and collect(external[arm], arm):
                        state['completed'][arm] = dict(job=external[arm]['name'], path=str(OUT / arm))
                        print('ARM_COMPLETE ' + arm, flush=True)
                    continue
                if selected and selected['status'] in ('Failed', 'Stopped') and arm not in state.get('completed', {}):
                    state.setdefault('failures', []).append(dict(name=selected_name, reason=selected['failure']))
                    state['selected'].pop(arm)
                    selected = None
                if selected is None:
                    selected = next((j for j in candidates if j.get('status') == 'InProgress'
                        and j['secondary'] in ('Downloading', 'Training')
                        and (not j.get('is_upgrade') or j.get('activated'))), None)
                    if selected:
                        state['selected'][arm] = selected['name']
                        print('Allocated ' + json.dumps(selected), flush=True)
                if selected:
                    # Keep provisioning alternatives queued until selected worker actually
                    # reaches training. Runtime failures remain visible in the final state.
                    if selected['secondary'] == 'Training':
                        for other in candidates:
                            if other['name'] != selected['name'] and other['status'] == 'InProgress':
                                if other.get('is_upgrade') and not selected.get('is_upgrade'):
                                    continue
                                stop(other['name'])
                    if selected['migration'] and (not state.get('migration') or state['migration'].get('target_job') != selected['name']):
                        state['migration'] = snapshot(selected)
                        if state['migration']:
                            state['migration']['target_job'] = selected['name']
                    if selected['migration'] and state.get('migration') and not state.get('migrated'):
                        loaded = objects(selected['prefix'] + '/resume.json.loaded')
                        if loaded:
                            stop(ORIGINAL)
                            state['migrated'] = dict(job=selected['name'], step=state['migration']['step'])
                            print('Migrated complete optimizer checkpoint ' + json.dumps(state['migrated']), flush=True)
                worker = selected if arm != ARMS[0] or state.get('migrated') else original
                if worker and arm not in state.setdefault('completed', {}) and collect(worker, arm):
                    state['completed'][arm] = dict(job=worker['name'], path=str(OUT / arm))
                    print('ARM_COMPLETE ' + arm, flush=True)
                    if worker['name'] == ORIGINAL:
                        # Full output is verified locally before stopping original's
                        # sequential bootstrap; external workers own the other arms.
                        stop(ORIGINAL)
                        for candidate in candidates:
                            stop(candidate['name'])
            save(state)
            print(json.dumps(dict(updated=state['updated_utc'], selected=state.get('selected'),
                                  completed=list(state.get('completed', {})))), flush=True)
            if len(state.get('completed', {})) == 3:
                metrics = report(OUT)
                if not metrics['complete']:
                    raise ValueError('Aggregate report incomplete')
                for filename in ('pilot_metrics.json', 'REWARD_PENALTY_PILOT.md'):
                    shutil.copy2(OUT / filename, EXPERIMENT / filename)
                aws('s3', 'sync', str(OUT), f's3://{BUCKET}/{PREFIX}/parallel-results/', '--only-show-errors', parse=False)
                # Retire every queued alternative before releasing idle-sleep
                # prevention. Winners finish their own artifact packaging.
                winners = {entry['job'] for entry in state['completed'].values()}
                for candidate in state['jobs']:
                    if candidate['name'] not in winners:
                        stop(candidate['name'])
                state['complete'] = True
                save(state)
                print('ALL_THREE_PILOTS_COMPLETE', flush=True)
                return
            errors = 0
        except (subprocess.CalledProcessError, OSError, ValueError) as error:
            errors += 1
            state['last_error'] = str(error)
            save(state)
            print(f'Monitor error {errors}: {error}', flush=True)
            if errors >= 20:
                raise
        time.sleep(30)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    if not state.get('launch_complete'):
        launch(state)
        state['launch_complete'] = True
        save(state)
    monitor(state)


if __name__ == '__main__':
    main()
