"""Colab-side GRPO run, as phases: extract -> install -> train -> package_adapter -> test_pass.

Two callers:
  * run_colab_grpo.py (Colab CLI) prepends BUNDLE_BASE64, BUNDLE_SHA256, MAX_STEPS, TRAIN_HOURS,
    TRAIN_ONLY and runs every phase in order.
  * notebooks/qwen35_9b_grpo3_colab.ipynb sets NOTEBOOK = True plus RUN_DIR / TRAIN_DIR on
    Google Drive, and calls one phase per cell.
Each phase is a separate process so GPU memory is released between them. The environment and
fast-kernel build match the zero-shot/three-shot runs exactly.
"""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

REPO = Path('/content/11711-sql-rewriting-project')
VENV = Path('/content/qwen-vllm-env')
PYTHON = str(VENV / 'bin/python')
RUN = Path(globals().get('RUN_DIR', '/content/qwen35-9b-colab-nf4-grpo3-v2-test-v1'))
TRAIN = Path(globals().get('TRAIN_DIR', '/content/grpo-train'))
SCRIPT = str(REPO / 'scripts/colab_grpo.py')
ENV = os.environ.copy()
ENV.update(MAX_JOBS='2', CAUSAL_CONV1D_FORCE_BUILD='TRUE',
    CUDA_HOME='/usr/local/cuda', VLLM_WORKER_MULTIPROC_METHOD='spawn',
    VLLM_NO_USAGE_STATS='1', HF_HUB_DISABLE_TELEMETRY='1',
    HF_HUB_DISABLE_PROGRESS_BARS='1', TOKENIZERS_PARALLELISM='false',
    GRPO_MERGED_DIR='/content/grpo-merged', PYTHONPATH=str(REPO / 'scripts'))
ENV['PATH'] = str(VENV / 'bin') + ':/usr/local/cuda/bin:' + ENV.get('PATH', '')


DRIVE_RUN = globals().get('DRIVE_RUN_DIR')   # notebook only: persistent copy of RUN


def restore():
    """New notebook session: bring back the run records saved on Drive."""
    if DRIVE_RUN and Path(DRIVE_RUN).exists() and not RUN.exists():
        shutil.copytree(DRIVE_RUN, RUN)
        print('Restored saved run records from Drive', flush=True)


def sync():
    """Copy RUN to Drive. RUN itself stays on local disk because the test-pass runner
    holds a file lock there, which a network-mounted Drive may not support."""
    if DRIVE_RUN and RUN.exists():
        shutil.copytree(RUN, DRIVE_RUN, dirs_exist_ok=True, ignore=shutil.ignore_patterns('*.lock', '*.part'))


_AUTOSYNC = []


def autosync(seconds=300):
    import threading, time
    if _AUTOSYNC:
        return
    def loop():
        while True:
            time.sleep(seconds)
            try:
                sync()
            except OSError as error:
                print('Drive sync failed; retrying later:', type(error).__name__, flush=True)
    _AUTOSYNC.append(threading.Thread(target=loop, daemon=True))
    _AUTOSYNC[0].start()


def extract(bundle_base64, bundle_sha256):
    raw = base64.b64decode(bundle_base64)
    if hashlib.sha256(raw).hexdigest() != bundle_sha256:
        raise ValueError('Source bundle changed')
    REPO.mkdir(exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if any(not (REPO / n).resolve().is_relative_to(REPO) for n in archive.namelist()):
            raise ValueError('Unsafe source bundle')
        archive.extractall(REPO)
    print('Verified source bundle', bundle_sha256, flush=True)


# GPUs the pinned stack supports: compute capability -> name. A100 is what the zero-shot and
# three-shot test passes used; L4 and H100 are accepted for training.
SUPPORTED_GPUS = {'8.0': 'A100', '8.9': 'L4', '9.0': 'H100'}


def gpu_capability():
    cap = subprocess.run(['nvidia-smi', '--query-gpu=compute_cap', '--format=csv,noheader'],
                         capture_output=True, text=True, check=True).stdout.split()[0]
    if cap not in SUPPORTED_GPUS:
        raise RuntimeError(f'Unsupported GPU (compute capability {cap}); use an A100, L4 or H100 runtime')
    return cap


def install(kernel_wheel=None):
    receipt = Path('/content/qwen-vllm-setup-complete.json')
    if receipt.exists() and Path(PYTHON).exists():
        print('Environment already installed in this session', flush=True); return
    subprocess.run(['nvidia-smi'], check=True)
    uv = shutil.which('uv')
    if not uv:
        subprocess.run([sys.executable, '-m', 'pip', 'install', 'uv'], check=True)
        uv = shutil.which('uv')
    subprocess.run([uv, 'venv', '--python', sys.executable, str(VENV)], check=True)
    # Inference pins are those of the zero-shot and three-shot runs; training adds TRL and PEFT.
    packages = ['vllm==0.34.0', 'vllm-bnb-plugin==0.0.3', 'torch==2.14.0',
        'transformers==5.22.2', 'bitsandbytes==0.50.2', 'duckdb==1.4.3',
        'flash-linear-attention[cuda]==0.6.0', 'fla-core==0.6.0',
        'trl==1.18.2', 'peft==0.21.3', 'datasets', 'accelerate', 'safetensors', 'huggingface_hub',
        'boto3', 'botocore[crt]', 'tokenizers', 'setuptools', 'wheel', 'ninja', 'pip']
    subprocess.run([uv, 'pip', 'install', '--python', PYTHON, *packages], check=True)
    # Same causal-conv1d 1.7.0 build as the earlier runs, compiled only for THIS GPU's
    # architecture (sm_80 on the A100 those runs used). CUDA source is unchanged.
    cap = gpu_capability(); arch = cap.replace('.', ''); capability_tuple = cap.replace('.', ',')
    ENV['TORCH_CUDA_ARCH_LIST'] = cap
    if kernel_wheel:
        wheel=Path(kernel_wheel)
        receipt_data=json.loads(wheel.with_name('receipt.json').read_text())
        if cap!='8.9' or hashlib.sha256(wheel.read_bytes()).hexdigest()!=receipt_data['sha256']:
            raise ValueError('Cached kernel checksum or GPU architecture differs')
        subprocess.run([PYTHON,'-m','pip','install',str(wheel),'--no-deps','--force-reinstall'],env=ENV,check=True)
        check='''import torch,torch.nn.functional as F
from causal_conv1d import causal_conv1d_fn
from fla.ops.gated_delta_rule import chunk_gated_delta_rule,fused_recurrent_gated_delta_rule
assert torch.__version__.split('+')[0]=='2.14.0' and torch.version.cuda.startswith('13.')
assert torch.cuda.get_device_capability(0)==(8,9)
x=torch.randn(1,8,16,device='cuda',dtype=torch.float16);w=torch.randn(8,4,device='cuda',dtype=torch.float16)
y=causal_conv1d_fn(x,w);reference=F.conv1d(x,w.unsqueeze(1),padding=3,groups=8)[...,:16]
torch.testing.assert_close(y,reference,rtol=.01,atol=.01)
torch.cuda.synchronize();print('Reused L4 kernel numerical check passed',flush=True)
'''
        subprocess.run([PYTHON,'-c',check],env=ENV,check=True)
        receipt.write_text(json.dumps({'status':'ready','gpu':'L4','cuda_arch':'sm_89',
            'reused_wheel_sha256':receipt_data['sha256'],'source':receipt_data['source']}))
        return
    metadata = json.load(urllib.request.urlopen('https://pypi.org/pypi/causal-conv1d/1.7.0/json', timeout=60))
    sdist = next(f for f in metadata['urls'] if f['packagetype'] == 'sdist')
    data = urllib.request.urlopen(sdist['url'], timeout=120).read()
    if hashlib.sha256(data).hexdigest() != sdist['digests']['sha256']:
        raise ValueError('Kernel source archive checksum differs')
    sources = Path('/content/causal-source')
    sources.mkdir(exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(sources, filter='data')
    setup = next(sources.glob('*/setup.py'))
    patched, count = re.subn(r'(?m)^(\s*)# HACK: The compiler flag',
        lambda m: m.group(1) + f'cc_flag = ["-gencode", "arch=compute_{arch},code=sm_{arch}"]  # SINGLE_GPU_BUILD\n\n' + m.group(0),
        setup.read_text(), count=1)
    if count != 1:
        raise ValueError('Pinned kernel build script differs')
    setup.write_text(patched)
    print(f'BUILDING_SM{arch}_ONLY_CAUSAL_KERNEL', flush=True)
    subprocess.run([PYTHON, '-m', 'pip', 'install', str(setup.parent), '--no-build-isolation', '--no-deps',
                    '--force-reinstall'], env=ENV, check=True)
    check = f'''import torch,torch.nn.functional as F
from causal_conv1d import causal_conv1d_fn
from fla.ops.gated_delta_rule import chunk_gated_delta_rule,fused_recurrent_gated_delta_rule
assert torch.cuda.get_device_capability(0)==({capability_tuple}),'GPU changed since the kernel build'
x=torch.randn(1,8,16,device='cuda',dtype=torch.float16);w=torch.randn(8,4,device='cuda',dtype=torch.float16)
y=causal_conv1d_fn(x,w);reference=F.conv1d(x,w.unsqueeze(1),padding=3,groups=8)[...,:16]
torch.testing.assert_close(y,reference,rtol=.01,atol=.01)
torch.cuda.synchronize();print('{SUPPORTED_GPUS[cap]} fast-kernel numerical check passed',flush=True)
'''
    subprocess.run([PYTHON, '-c', check], env=ENV, check=True)
    receipt.write_text(json.dumps({'status': 'ready', 'cuda_arch': 'sm_' + arch, 'gpu': SUPPORTED_GPUS[cap],
        'causal_sdist_sha256': sdist['digests']['sha256'],
        'patched_build_script_sha256': hashlib.sha256(patched.encode()).hexdigest()}))


def stream(command, log_name):
    with Path('/content/' + log_name).open('a') as log:
        process = subprocess.Popen(command, cwd=REPO, env=ENV, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
        for line in process.stdout:
            print(line, end='', flush=True); log.write(line); log.flush()
        if process.wait():
            raise RuntimeError(f'{Path(command[2]).name} {command[3]} failed; inspect /content/{log_name}')


def train(max_steps, train_hours):
    print('GRPO_TRAINING_STARTING', flush=True)
    if (RUN / 'grpo_training.json').exists():
        print('Training already finished for this run', flush=True); return
    stream([PYTHON, '-u', SCRIPT, 'train', '--work-dir', str(RUN), '--train-dir', str(TRAIN),
            '--max-steps', str(max_steps), '--train-hours', str(train_hours),
            '--verification-workers', str(globals().get('VERIFICATION_WORKERS', 2)),
            *(['--vllm-rollouts'] if globals().get('VLLM_ROLLOUTS') else []),
            *(['--vllm-probe'] if globals().get('VLLM_PROBE') else [])], 'grpo-train.log')


def package_adapter():
    """Adapter plus training records in one small zip (also what a pilot downloads)."""
    with zipfile.ZipFile('/content/grpo-adapter.zip.part', 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted((TRAIN / 'adapter').iterdir()):
            archive.write(path, 'adapter/' + path.name)
        for name in ('grpo_training.json', 'train_pool.jsonl', 'training_log.jsonl', 'reward_log.jsonl', 'completion_log.jsonl', 'train_explain_analyze.jsonl', 'train_prompt_inputs.jsonl',
                     'vllm-sync.jsonl', 'vllm-probe.json', 'rollout_generation.jsonl', 'rollout_benchmark.json'):
            if (RUN / name).exists():
                archive.write(RUN / name, name)
        if Path('/content/grpo-train.log').exists():
            archive.write('/content/grpo-train.log', 'grpo-train.log')
    os.replace('/content/grpo-adapter.zip.part', '/content/grpo-adapter.zip')
    print('GRPO_TRAINING_FINISHED', flush=True)


def test_pass():
    gpu = SUPPORTED_GPUS[gpu_capability()]
    if gpu != 'A100' and not globals().get('ALLOW_NON_A100_TEST_PASS'):
        raise RuntimeError(f'The test pass needs an A100 to match the zero-shot run (this runtime has an {gpu}). '
                           'Set ALLOW_NON_A100_TEST_PASS = True to run anyway; the GPU is recorded per response.')
    print('GRPO_MERGE_STARTING', flush=True)
    stream([PYTHON, '-u', SCRIPT, 'merge', '--train-dir', str(TRAIN)], 'grpo-merge.log')
    subprocess.run([PYTHON, SCRIPT, 'prepare', '--work-dir', str(RUN)], cwd=REPO, env=ENV, check=True)
    print('GRPO_GENERATION_STARTING', flush=True)
    command = [PYTHON, '-u', str(REPO / 'scripts/colab_vllm_zero_shot.py'), '--grpo',
        '--work-dir', str(RUN), '--concurrency', '4']
    with Path('/content/qwen-vllm-run.log').open('a') as log:
        process = subprocess.Popen(command, cwd=REPO, env=ENV,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in process.stdout:
            print(line, end='', flush=True)
            log.write(line)
            log.flush()
        if process.wait():
            raise RuntimeError('GRPO test-pass worker failed; inspect the saved log')
    print('GRPO_GENERATION_FINISHED', flush=True)


if not globals().get('NOTEBOOK'):
    try:
        extract(BUNDLE_BASE64, BUNDLE_SHA256)
        install()
        train(MAX_STEPS, TRAIN_HOURS)
        package_adapter()
        if not TRAIN_ONLY:   # a pilot stops here; the controller downloads the zip
            test_pass()
    except BaseException as error:
        Path('/content/grpo-bootstrap-error.json').write_text(json.dumps({
            'error_type': type(error).__name__, 'error': str(error)}))
        raise
