"""Run one assigned penalty on a Colab A100 with S3 inputs and checkpoint backup."""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import threading
import shlex
import shutil
import time

from launch_reward_penalty_pilot import aws, BUCKET, PREFIX, WORK, package
from prepare_reward_penalty_pilot import CHANNELS
from parallel_reward_penalty_pilot import snapshot

CLI = ['uvx', '--from', 'google-colab-cli', 'colab', '--auth', 'oauth2']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', required=True)
    parser.add_argument('--arm', choices=['same-plan-0p5', 'same-plan-1p0', 'same-plan-2p0'], required=True)
    parser.add_argument('--resume-original', action='store_true')
    parser.add_argument('--resume-prefix', help='Experiment-scoped completed arm checkpoint prefix')
    parser.add_argument('--reuse-session', action='store_true')
    parser.add_argument('--resume-local', action='store_true')
    args = parser.parse_args()
    import boto3
    from botocore.config import Config
    # Use a refreshable process provider: AWS login credentials last much less
    # than the browser login session. Static exported keys cannot last overnight.
    import botocore.session
    profile = WORK / ('colab-transfer-' + args.session + '.config')
    original_config = os.environ.get('AWS_CONFIG_FILE', str(Path.home() / '.aws/config'))
    process_command = shlex.join(['/usr/bin/env', 'AWS_CONFIG_FILE=' + original_config,
        shutil.which('aws'), 'configure', 'export-credentials', '--profile', 'default', '--format', 'process'])
    profile.write_text('[profile colab-transfer]\nregion = us-east-2\ncredential_process = ' + process_command + '\n')
    session = botocore.session.Session(profile='colab-transfer')
    session.set_config_variable('config_file', str(profile))
    s3 = boto3.Session(botocore_session=session).client('s3', region_name='us-east-2',
        config=Config(signature_version='s3v4', retries={'mode': 'standard', 'total_max_attempts': 6},
                      user_agent_appid='AWSSkill-SageMaker'))
    arm = args.arm
    prefix = PREFIX + '/colab/' + args.session
    source, golden = package()
    aws('s3', 'sync', str(source), f's3://{BUCKET}/{prefix}/input/source/', '--only-show-errors', parse=False)
    config = dict(arm=arm, reuse_session=args.reuse_session, resume_local=args.resume_local,
        penalty={'same-plan-0p5': .5, 'same-plan-1p0': 1., 'same-plan-2p0': 2.}[arm], inputs=[])
    def add(key, path, size=None):
        if size is None:
            size = s3.head_object(Bucket=BUCKET, Key=key)['ContentLength']
        config['inputs'].append(dict(key=key, url=s3.generate_presigned_url('get_object', Params={'Bucket': BUCKET, 'Key': key}, ExpiresIn=600),
                                     path=path, bytes=size))
    add(prefix + '/input/source/project.tar.gz', '/content/reward-pilot/project.tar.gz', (source / 'project.tar.gz').stat().st_size)
    for obj in aws('s3api', 'list-objects-v2', '--bucket', BUCKET, '--prefix', PREFIX + '/input/golden/').get('Contents', []):
        relative = obj['Key'].split('/input/golden/', 1)[1]
        add(obj['Key'], '/golden/' + relative, obj['Size'])
    for filename, (channel, relative) in CHANNELS.items():
        add('datasets/v1/benchmarks/' + relative, '/opt/ml/input/data/' + channel + '/' + filename)
    if args.resume_original or args.resume_prefix:
        if arm != 'same-plan-0p5':
            if args.resume_original:
                raise ValueError('Original checkpoint is the -0.5 arm only')
        if args.resume_prefix and not args.resume_prefix.startswith(PREFIX + '/'):
            raise ValueError('Resume source is outside this approved experiment')
        manifest = snapshot(dict(prefix=prefix), args.resume_prefix, arm)
        if not manifest:
            raise ValueError('No complete original checkpoint available')
        config['resume_step'] = manifest['step']
        config['resume'] = f'/content/rl-checkpoints/{arm}/checkpoints/checkpoint-{manifest["step"]}'
        for item in manifest['files']:
            add(item['key'], config['resume'] + '/' + item['relative'], item['bytes'])
        for item in manifest['history']:
            add(item['key'], '/content/rl-checkpoints/' + arm + '/' + item['relative'])
        config['source_world_size'] = manifest['source_world_size']
    config['upload_prefix'] = prefix + '/checkpoints/'
    config['post'] = s3.generate_presigned_post(BUCKET, config['upload_prefix'] + '${filename}',
        Conditions=[['starts-with', '$key', config['upload_prefix']], ['content-length-range', 0, 2 << 30]], ExpiresIn=600)
    encoded = base64.b64encode(json.dumps(config).encode()).decode()
    remote = Path(__file__).with_name('colab_reward_penalty_worker.py').read_text()
    # Inject scoped URLs via stdin, never shell args or stdout.
    program = remote + '\nimport base64\nmain(json.loads(base64.b64decode(' + repr(encoded) + ')))\n'
    registration = dict(session=args.session, name=args.session, arm=arm, provider='colab',
        checkpoint_prefix=prefix + '/checkpoints/', resume_step=config.get('resume_step', 0), phase='starting')
    marker = WORK / (args.session + '.json')
    marker.write_text(json.dumps(registration, indent=2))
    key = WORK / 'colab_id_ed25519'
    log = (WORK / (args.session + '.log')).open('a')
    command = CLI + ['ssh', '-s', args.session, '-i', str(key)]
    if args.reuse_session:
        command += ['--force']
    command += ['--', 'python3', '-c', 'import sys,base64;exec(base64.b64decode(sys.stdin.readline()))']
    refresh_stop = threading.Event()
    input_lock = threading.Lock()
    def refresh_transfers():
        path = WORK / (args.session + '.transfer-control.json')
        while not refresh_stop.wait(30):
            try:
                control = dict(post=s3.generate_presigned_post(BUCKET, config['upload_prefix'] + '${filename}',
                    Conditions=[['starts-with', '$key', config['upload_prefix']], ['content-length-range', 0, 2 << 30]], ExpiresIn=600),
                    inputs={item['path']: s3.generate_presigned_url('get_object',
                        Params={'Bucket': BUCKET, 'Key': item['key']}, ExpiresIn=600) for item in config['inputs']})
                path.write_text(json.dumps(control))
                path.chmod(0o600)
                with input_lock:
                    if process.poll() is None:
                        process.stdin.write(json.dumps(control) + '\n')
                        process.stdin.flush()
            except Exception as error:
                print('Transfer refresh will retry: ' + type(error).__name__, flush=True)
    refresh_thread = threading.Thread(target=refresh_transfers, daemon=True)
    refresh_thread.start()
    print('Starting assigned Colab worker: ' + json.dumps(registration), flush=True)
    try:
        for attempt in range(3):
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, text=True)
            with input_lock:
                process.stdin.write(base64.b64encode(program.encode()).decode() + '\n')
                process.stdin.flush()
            process.wait()
            process.stdin.close()
            if process.returncode == 0:
                break
            # Retry setup/import failures on the same allocated GPU. Never roll
            # back a newer completed optimizer checkpoint to the original one.
            listing = aws('s3api', 'list-objects-v2', '--bucket', BUCKET,
                '--prefix', registration['checkpoint_prefix'] + arm + '/checkpoints/').get('Contents', [])
            steps = [int(x['Key'].split('/checkpoint-')[1].split('/')[0]) for x in listing
                     if x['Key'].endswith('/completed_queries.json')]
            if steps and max(steps) > config.get('resume_step', 0):
                break
            print(f'Colab setup attempt {attempt + 1} exited; retrying on the same GPU.', flush=True)
            time.sleep(5)
        registration.update(phase='exited', exit_code=process.returncode)
        marker.write_text(json.dumps(registration, indent=2))
    finally:
        refresh_stop.set()
        refresh_thread.join(timeout=45)
        log.close()
        subprocess.run(CLI + ['stop', '-s', args.session], check=False)
    if process.returncode:
        raise RuntimeError('Colab worker failed; see its log and uploaded checkpoint receipts')


if __name__ == '__main__':
    main()
