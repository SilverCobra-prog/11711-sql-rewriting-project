"""Colab GPU worker with frozen inputs and prefix-scoped S3 checkpoint uploads.

The controller sends a short-lived S3 POST policy, never AWS account credentials.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import signal
import xml.etree.ElementTree as ET

CONTROL = Path('/content/reward-pilot/transfer-control.json')


def download(item):
    path = Path(item['path'])
    path.parent.mkdir(parents=True, exist_ok=True)
    if item.get('bytes') is not None and path.exists() and path.stat().st_size == item['bytes']:
        return
    for attempt in range(4):
        try:
            url = item['url']
            if CONTROL.exists():
                url = json.loads(CONTROL.read_text()).get('inputs', {}).get(str(path), url)
            with urllib.request.urlopen(url, timeout=120) as response, path.open('wb') as target:
                while chunk := response.read(8 << 20):
                    target.write(chunk)
            if item.get('bytes') is not None and path.stat().st_size != item['bytes']:
                raise ValueError('Input transfer size mismatch: ' + path.name)
            if item.get('sha256'):
                digest = hashlib.file_digest(path.open('rb'), 'sha256').hexdigest()
                if digest != item['sha256']:
                    raise ValueError('Input checksum mismatch: ' + path.name)
            return
        except Exception:
            if attempt == 3:
                raise RuntimeError('Input download failed for ' + str(path)) from None
            time.sleep(3)


def main(config):
    root = Path('/content/reward-pilot')
    artifacts = Path('/content/rl-checkpoints')
    artifacts.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    CONTROL.write_text(json.dumps(dict(post=config['post'], inputs={})))
    def receive_transfers():
        for line in sys.stdin:
            control = json.loads(line)
            temporary = CONTROL.with_suffix('.tmp')
            temporary.write_text(json.dumps(control))
            temporary.replace(CONTROL)
    threading.Thread(target=receive_transfers, daemon=True).start()
    if config.get('reuse_session'):
        # Only this pilot's old subprocesses; retain the VM, disks and caches.
        for line in subprocess.check_output(['ps', '-eo', 'pid=,args='], text=True).splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) != 2 or int(parts[0]) == os.getpid():
                continue
            if '/content/reward-pilot/project/scripts/train_iterative_grpo.py' in parts[1] or parts[1] in ('python3 -', '/usr/bin/python3 -'):
                try:
                    os.kill(int(parts[0]), signal.SIGTERM)
                except ProcessLookupError:
                    pass
        time.sleep(3)
    print(subprocess.check_output(['nvidia-smi', '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader'], text=True), flush=True)
    # Colab's old torchao and RAPIDS packages conflict with the pinned runtime.
    # A clean environment also prevents unrelated notebook packages from loading.
    # Colab's system Python omits ensurepip, so use uv to create/populate it.
    subprocess.run([sys.executable, '-m', 'pip', 'install', 'uv'], check=True)
    if not (config.get('reuse_session') and (root / 'venv/bin/python').exists()):
        subprocess.run([sys.executable, '-m', 'uv', 'venv', '--clear', '--python',
                        sys.executable, str(root / 'venv')], check=True)
    runtime_python = str(root / 'venv/bin/python')
    subprocess.run([sys.executable, '-m', 'uv', 'pip', 'install', '--python', runtime_python, 'torch==2.14.0',
        'transformers==5.22.2', 'trl==1.18.2', 'peft==0.21.3', 'vllm==0.34.0', 'duckdb==1.4.3',
        'datasets', 'accelerate', 'safetensors', 'huggingface_hub', 'pillow', 'requests'], check=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(download, config['inputs']))
    with tarfile.open(root / 'project.tar.gz') as archive:
        archive.extractall(root, filter='data')
    project = root / 'project'
    os.environ.update(PYTHONPATH=f'{project}/scripts:{project}/duckrl', HF_HOME='/content/hf-cache',
                      TOKENIZERS_PARALLELISM='false', OMP_NUM_THREADS='2',
                      PYTORCH_CUDA_ALLOC_CONF='expandable_segments:True')
    run_dir = artifacts / config['arm']
    run_dir.mkdir(exist_ok=True)
    if config.get('resume_local'):
        available = []
        for path in (run_dir / 'checkpoints').glob('checkpoint-*'):
            if (path / 'completed_queries.json').exists() and (path / 'optimizer.pt').exists():
                available.append((int(path.name.split('-')[-1]), path))
        if available:
            step, checkpoint = max(available)
            if step > config.get('resume_step', 0):
                config.update(resume=str(checkpoint), resume_step=step)
                print(f'Resuming latest local completed checkpoint: {step}', flush=True)
    if config.get('resume'):
        state = json.loads((Path(config['resume']) / 'trainer_state.json').read_text())
        if state['global_step'] != config['resume_step']:
            raise ValueError('Wrong checkpoint step after transfer')
        prompts = json.loads((Path(config['resume']) / 'completed_queries.json').read_text())
        if prompts['same_plan_reward'] != -config['penalty']:
            raise ValueError('Wrong checkpoint penalty')
        sys.path.insert(0, str(project / 'scripts'))
        from reward_pilot_resume import trim_history
        trim_history(run_dir, config['resume_step'], config.get('source_world_size', 1))
        if config.get('source_world_size', 1) > 1:
            import shutil
            shutil.copy2(Path(config['resume']) / 'rng_state_0.pth', Path(config['resume']) / 'rng_state.pth')
    else:
        # Fresh-base retries must not count diagnostics from abandoned rollouts.
        discarded = run_dir / ('discarded-attempt-' + str(time.time_ns()))
        for path in [run_dir / 'training_log.jsonl', *run_dir.glob('final_rewards_rank*.jsonl')]:
            if path.exists():
                discarded.mkdir(exist_ok=True)
                path.replace(discarded / path.name)
    import requests
    stop_upload = threading.Event()
    upload_errors = []
    uploaded = {}

    def sync():
        # Upload checkpoint completion markers and the final receipt after weights.
        paths = sorted((p for p in artifacts.rglob('*') if p.is_file()),
                       key=lambda p: (p.name in ('completed_queries.json', 'grpo_training.json'), str(p)))
        for path in paths:
            relative = path.relative_to(artifacts).as_posix()
            if relative.startswith(config['arm'] + '/checkpoints/'):
                checkpoint = next((p for p in path.parents if p.name.startswith('checkpoint-')), None)
                if checkpoint and not (checkpoint / 'completed_queries.json').exists():
                    continue
            stat = path.stat()
            signature = (stat.st_size, stat.st_mtime_ns)
            if uploaded.get(relative) == signature:
                continue
            transfer = json.loads(CONTROL.read_text()) if CONTROL.exists() else dict(post=config['post'])
            post = transfer['post']
            fields = {**post['fields'], 'key': config['upload_prefix'] + relative}
            with path.open('rb') as stream:
                response = requests.post(post['url'], data=fields,
                    files={'file': (path.name, stream)}, timeout=(300, 300))
            if response.status_code not in (200, 201, 204):
                try:
                    code = ET.fromstring(response.content).findtext('Code')
                except ET.ParseError:
                    code = 'non-XML response'
                raise RuntimeError(f'Checkpoint upload HTTP {response.status_code}: {code}')
            uploaded[relative] = signature

    def uploader():
        while not stop_upload.wait(30):
            try:
                sync()
            except Exception as error:
                upload_errors.append(type(error).__name__)
                print('Checkpoint upload will retry: ' + str(error), flush=True)

    thread = threading.Thread(target=uploader, daemon=True)
    thread.start()
    command = [runtime_python, '-m', 'torch.distributed.run', '--standalone', '--nnodes=1', '--nproc-per-node=1',
        str(project / 'scripts/train_iterative_grpo.py'), '--max-steps', '25', '--golden-prepared-dir', '/golden',
        '--training-split', str(project / 'benchmarks/splits/v8'), '--query-indices',
        str(project / 'benchmarks/experiments/reward-penalty-pilot-20261208/train.indices.json'),
        '--same-plan-penalty', str(config['penalty']), '--train-hours', '10', '--output-dir', str(run_dir),
        '--local-run-dir', '/tmp/colab-reward-run', '--db-dir', '/tmp/colab-reward-dbs',
        '--verification-timeout-s', '60', '--sql-wall-budget-s', '300', '--rollout-backend', 'vllm',
        '--rollout-generation-batch-size', '4']
    if config.get('resume'):
        command += ['--resume-from-checkpoint', config['resume']]
    result = subprocess.run(command, cwd=project)
    stop_upload.set()
    thread.join(timeout=600)
    (artifacts / 'worker_exit.json').write_text(json.dumps(dict(
        exit_code=result.returncode, arm=config['arm'], resume_step=config.get('resume_step'),
        upload_retries=len(upload_errors), finished_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))))
    for attempt in range(5):
        try:
            sync()
            break
        except Exception:
            if attempt == 4:
                raise
            time.sleep(10)
    if result.returncode:
        raise RuntimeError('GRPO worker failed; checkpoints and exit receipt uploaded')
    print('COLAB_PILOT_COMPLETE ' + config['arm'], flush=True)
