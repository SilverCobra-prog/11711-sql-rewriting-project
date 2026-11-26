"""Colab-side setup; the local controller prepends a verified BUNDLE_BASE64 ZIP."""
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

raw = base64.b64decode(BUNDLE_BASE64)
if hashlib.sha256(raw).hexdigest() != BUNDLE_SHA256:
    raise ValueError('Source bundle changed')
repo = Path('/content/11711-sql-rewriting-project')
repo.mkdir(exist_ok=True)
with zipfile.ZipFile(io.BytesIO(raw)) as archive:
    if any(not (repo / n).resolve().is_relative_to(repo) for n in archive.namelist()):
        raise ValueError('Unsafe source bundle')
    archive.extractall(repo)
subprocess.run(['nvidia-smi'], check=True)
uv = shutil.which('uv')
if not uv:
    subprocess.run([sys.executable, '-m', 'pip', 'install', 'uv'], check=True)
    uv = shutil.which('uv')
venv = Path('/content/qwen-vllm-env')
subprocess.run([uv, 'venv', '--python', sys.executable, str(venv)], check=True)
python = str(venv / 'bin/python')
packages = ['vllm==0.34.0', 'vllm-bnb-plugin==0.0.3', 'torch==2.14.0',
    'transformers==5.22.2', 'bitsandbytes==0.50.2', 'duckdb==1.4.3',
    'flash-linear-attention[cuda]==0.6.0', 'fla-core==0.6.0',
    'boto3', 'botocore[crt]', 'tokenizers', 'setuptools', 'wheel', 'ninja', 'pip']
subprocess.run([uv, 'pip', 'install', '--python', python, *packages], check=True)
env = os.environ.copy()
env.update(MAX_JOBS='2', TORCH_CUDA_ARCH_LIST='8.0', CAUSAL_CONV1D_FORCE_BUILD='TRUE',
    CUDA_HOME='/usr/local/cuda', VLLM_WORKER_MULTIPROC_METHOD='spawn',
    VLLM_NO_USAGE_STATS='1', HF_HUB_DISABLE_TELEMETRY='1',
    HF_HUB_DISABLE_PROGRESS_BARS='1', TOKENIZERS_PARALLELISM='false')
env['PATH'] = str(venv / 'bin') + ':/usr/local/cuda/bin:' + env.get('PATH', '')

# Build the same 1.7.0 kernel for this A100 alone. The upstream build otherwise
# compiles many unused GPU architectures. Only build flags change; CUDA source
# remains untouched and a numerical check follows installation.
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
original = setup.read_text()
patched, count = re.subn(r'(?m)^(\s*)# HACK: The compiler flag',
    lambda m: m.group(1) + 'cc_flag = ["-gencode", "arch=compute_80,code=sm_80"]  # A100_ONLY_BUILD\n\n' + m.group(0),
    original, count=1)
if count != 1:
    raise ValueError('Pinned kernel build script differs')
setup.write_text(patched)
print('BUILDING_A100_ONLY_CAUSAL_KERNEL', flush=True)
subprocess.run([python, '-m', 'pip', 'install', str(setup.parent), '--no-build-isolation', '--no-deps'],
    env=env, check=True)
check = '''import torch,torch.nn.functional as F
from causal_conv1d import causal_conv1d_fn
from fla.ops.gated_delta_rule import chunk_gated_delta_rule,fused_recurrent_gated_delta_rule
assert torch.cuda.get_device_capability(0)==(8,0)
x=torch.randn(1,8,16,device='cuda',dtype=torch.float16);w=torch.randn(8,4,device='cuda',dtype=torch.float16)
y=causal_conv1d_fn(x,w);reference=F.conv1d(x,w.unsqueeze(1),padding=3,groups=8)[...,:16]
torch.testing.assert_close(y,reference,rtol=.01,atol=.01)
torch.cuda.synchronize();print('A100 fast-kernel numerical check passed',flush=True)
'''
subprocess.run([python, '-c', check], env=env, check=True)
Path('/content/qwen-vllm-setup-complete.json').write_text(json.dumps({'status': 'ready',
    'cuda_arch': 'sm_80', 'causal_sdist_sha256': sdist['digests']['sha256'],
    'patched_build_script_sha256': hashlib.sha256(patched.encode()).hexdigest()}))
run = '/content/qwen35-9b-colab-nf4-three-shot-test-v1'
subprocess.run([python, str(repo / 'scripts/colab_few_shot.py'), 'prepare', '--work-dir', run],
    cwd=repo, env=env, check=True)
print('FEW_SHOT_GENERATION_STARTING', flush=True)
command = [python, '-u', str(repo / 'scripts/colab_vllm_zero_shot.py'), '--few-shot',
    '--work-dir', run, '--concurrency', '4']
with Path('/content/qwen-vllm-run.log').open('a') as log:
    process = subprocess.Popen(command, cwd=repo, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in process.stdout:
        print(line, end='', flush=True)
        log.write(line)
        log.flush()
    if process.wait():
        raise RuntimeError('Few-shot worker failed; inspect the saved log')
print('FEW_SHOT_GENERATION_FINISHED', flush=True)
