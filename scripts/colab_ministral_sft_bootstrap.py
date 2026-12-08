"""Colab VM orchestrator for the Ministral Effi-SQL SFT experiments.

run_colab_ministral_sft.py prepends BUNDLE_BASE64, BUNDLE_SHA256, EXPERIMENTS, SMOKE,
EXPECTED_GPU, SERVE_QUANTIZATION, TRAIN_QUANTIZATION, ADAPTERS and DATABASES, then runs this file detached on the VM. Phases:
  extract -> install -> download -> for each experiment: [train | iterative GRPO | uploaded adapter -> merge]
  -> generate -> package
An experiment with 'adapter' reuses an adapter trained earlier: the bootstrap prints
MINISTRAL_SFT_UPLOAD_ADAPTERS, the controller uploads the files to ADAPTER_DIR/<name>/ and
then an UPLOAD_DONE file, and the bootstrap checks every file against ADAPTERS (SHA-256).
Each experiment's outputs are zipped to /content/ministral-sft/out/<experiment>.zip as soon
as it finishes, so the controller can download it even if a later phase fails.
Markers printed for the controller: MINISTRAL_SFT_READY, MINISTRAL_SFT_EXPERIMENT_DONE <name>,
MINISTRAL_SFT_ALL_DONE. A failure writes /content/ministral-sft/error.json.
"""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

WORK = Path('/content/ministral-sft')
REPO = WORK / 'repo'
VENV = Path('/content/ministral-env')
PYTHON = str(VENV / 'bin/python')
MODEL_DIR = Path('/content/models/ministral-3-14b-instruct-bf16')
OUT = WORK / 'out'
ADAPTER_DIR = WORK / 'adapters'
ENV = os.environ.copy()
ENV.update(VLLM_WORKER_MULTIPROC_METHOD='spawn', VLLM_NO_USAGE_STATS='1', HF_HUB_DISABLE_TELEMETRY='1',
           HF_HUB_DISABLE_PROGRESS_BARS='1', TOKENIZERS_PARALLELISM='false', HF_HUB_ENABLE_HF_TRANSFER='1',
           PYTHONPATH=str(REPO / 'scripts') + ':' + str(REPO / 'duckrl'))
ENV['PATH'] = str(VENV / 'bin') + ':/usr/local/cuda/bin:' + ENV.get('PATH', '')
# FlashInfer's top-k/top-p sampler is compiled on first use, and the venv's pip nvcc does not match
# its bundled CUDA headers (the build fails on an A100). vLLM's PyTorch sampler needs no build and
# gives the same greedy decoding.
ENV['VLLM_USE_FLASHINFER_SAMPLER'] = '0'
# Same inference/training stack as the GRPO runs on Colab A100 (vLLM 0.34 + torch 2.14 +
# transformers 5.22.2 + PEFT 0.21.3 + bitsandbytes 0.50.2), which supports Mistral3 / Ministral 3.
PACKAGES = ['vllm==0.34.0', 'torch==2.14.0', 'transformers==5.22.2', 'peft==0.21.3', 'bitsandbytes==0.50.2',
            'accelerate', 'safetensors', 'huggingface_hub[hf_transfer]', 'tokenizers', 'duckdb==1.4.3', 'trl==1.18.2']


def progress(**fields):
    path = WORK / 'progress.json'
    previous = json.loads(path.read_text()) if path.exists() else {}
    path.write_text(json.dumps({**previous, **fields}, indent=2))


def run(step, *args, log):
    command = [PYTHON, '-u', str(REPO / 'scripts/colab_ministral_sft.py'), step, *map(str, args)]
    # Expandable segments help training fragmentation but conflict with vLLM's memory pool.
    env = {**ENV, 'PYTORCH_CUDA_ALLOC_CONF': 'expandable_segments:True'} if step in ('train', 'grpo') else ENV
    with (WORK / log).open('a') as stream:
        process = subprocess.Popen(command, cwd=REPO, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
        for line in process.stdout:
            print(line, end='', flush=True); stream.write(line); stream.flush()
        if process.wait():
            raise RuntimeError(f'{step} failed; see {WORK / log}')


def extract():
    raw = base64.b64decode(BUNDLE_BASE64)
    if hashlib.sha256(raw).hexdigest() != BUNDLE_SHA256:
        raise ValueError('Source bundle changed in transit')
    REPO.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if any(not (REPO / n).resolve().is_relative_to(REPO.resolve()) for n in archive.namelist()):
            raise ValueError('Unsafe source bundle')
        archive.extractall(REPO)
    print('Verified source bundle', BUNDLE_SHA256, flush=True)


def install():
    gpu = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total,compute_cap', '--format=csv,noheader'],
                         capture_output=True, text=True, check=True).stdout.strip()
    progress(gpu=gpu)
    print('GPU', gpu, flush=True)
    if EXPECTED_GPU not in gpu:
        raise RuntimeError(f'Expected an {EXPECTED_GPU}; got {gpu}')
    if (VENV / 'ready.json').exists():
        return
    uv = shutil.which('uv')
    if not uv:
        subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'uv'], check=True)
        uv = shutil.which('uv')
    subprocess.run([uv, 'venv', '--python', sys.executable, str(VENV)], check=True)
    subprocess.run([uv, 'pip', 'install', '--python', PYTHON, *PACKAGES], check=True)
    versions = subprocess.run([PYTHON, '-c', 'import torch,vllm,transformers,peft,json;print(json.dumps({'
        '"torch":torch.__version__,"vllm":vllm.__version__,"transformers":transformers.__version__,'
        '"peft":peft.__version__,"bitsandbytes":__import__("bitsandbytes").__version__,"cuda":torch.cuda.is_available()}))'], env=ENV, capture_output=True, text=True, check=True)
    (VENV / 'ready.json').write_text(versions.stdout)
    progress(environment=json.loads(versions.stdout))
    print('Environment', versions.stdout.strip(), flush=True)


def package(name, folder):
    part = OUT / f'{name}.zip.part'
    with zipfile.ZipFile(part, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob('*')):
            if path.is_file():
                archive.write(path, path.relative_to(folder).as_posix())
        for log in ('progress.json', f'{name}.log'):
            if (WORK / log).exists():
                archive.write(WORK / log, log)
    part.replace(OUT / f'{name}.zip')


def uploaded_adapter(source, timeout=3 * 3600):
    folder = ADAPTER_DIR / source
    deadline = time.time() + timeout
    while not (folder / 'UPLOAD_DONE').exists():
        if time.time() > deadline:
            raise TimeoutError(f'adapter {source} was not uploaded')
        time.sleep(10)
    for name, digest in ADAPTERS[source].items():
        path = folder / name
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f'uploaded adapter file {source}/{name} is missing or corrupt')
    print('Verified uploaded adapter', source, flush=True)
    return folder


def experiment(name):
    import ministral_sft_common as common
    spec = common.EXPERIMENTS[name]
    folder = WORK / 'experiments' / name
    folder.mkdir(parents=True, exist_ok=True)
    data = REPO / 'benchmarks/sft/ministral_effi'
    serve = MODEL_DIR
    if spec['train']:
        progress(**{name: 'training'})
        run('train', '--model-dir', MODEL_DIR, '--data', data / spec['train'], '--out', folder,
            *(['--max-steps', 2, '--limit', 16] if SMOKE else []), log=f'{name}.log')
        progress(**{name: 'merging'})
        serve = Path('/content/merged') / name
        run('merge', '--model-dir', MODEL_DIR, '--adapter', folder / 'adapter', '--out', serve, log=f'{name}.log')
    elif spec.get('grpo_penalty') is not None:
        progress(**{name: 'grpo'})
        run('grpo', '--model-dir', MODEL_DIR, '--tasks', data / common.GRPO_TASKS, '--out', folder,
            '--penalty', spec['grpo_penalty'], '--db-dir', '/content/tpc-dbs',
            *(['--max-steps', 2] if SMOKE else []), log=f'{name}.log')
        progress(**{name: 'merging'})
        serve = Path('/content/merged') / name
        run('merge', '--model-dir', MODEL_DIR, '--adapter', folder / 'adapter', '--out', serve, log=f'{name}.log')
    elif spec.get('iterative_penalty') is not None:
        progress(**{name: 'iterative grpo'})
        run('iterative-grpo', '--model-dir', MODEL_DIR, '--query-set', REPO / common.RL_QUERY_SET,
            '--prepared-dir', Path('/content/golden-rl'), '--out', folder, '--penalty', spec['iterative_penalty'],
            '--experiment', name, '--train-hours', common.RL_TRAIN_HOURS, '--quantization', TRAIN_QUANTIZATION,
            *(['--limit', 8] if SMOKE else []), log=f'{name}.log')   # smoke: 8 queries = 2 updates
        progress(**{name: 'merging'})
        serve = Path('/content/merged') / name
        run('merge', '--model-dir', MODEL_DIR, '--adapter', folder / 'adapter', '--out', serve, log=f'{name}.log')
    elif spec.get('adapter'):
        progress(**{name: 'waiting for adapter'})
        adapter = uploaded_adapter(spec['adapter'])
        progress(**{name: 'merging'})
        serve = Path('/content/merged') / name
        run('merge', '--model-dir', MODEL_DIR, '--adapter', adapter, '--out', serve, log=f'{name}.log')
        (folder / 'adapter_source.json').write_text(json.dumps({'adapter': spec['adapter'],
                                                                'sha256': ADAPTERS[spec['adapter']]}, indent=2))
    progress(**{name: 'generating'})
    evals = [arg for key in spec['eval'] for arg in ('--eval', data / common.EVAL_FILES[key])]
    if spec.get('toolloop'):
        run('toolloop', '--model-dir', serve, *evals, '--out', folder / 'responses.jsonl',
            '--quantization', SERVE_QUANTIZATION, '--split', REPO / 'benchmarks/splits/v8',
            '--work', Path('/content/toolloop-work'), *(['--limit', 4] if SMOKE else []), log=f'{name}.log')
    else:
        run('generate', '--model-dir', serve, *evals, '--out', folder / 'responses.jsonl',
            '--quantization', SERVE_QUANTIZATION,
            *(['--limit', 4] if SMOKE else []), log=f'{name}.log')
    if serve != MODEL_DIR:
        shutil.rmtree(serve)   # 28 GB; the adapter is kept
    progress(**{name: 'done'})
    package(name, folder)
    print('MINISTRAL_SFT_EXPERIMENT_DONE', name, flush=True)


def fetch_databases():
    """Benchmark databases for the tool loop, from presigned S3 URLs; SHA-256 checked.

    The URLs carry the controller's short-lived sign-in token, so every request is opened
    at once, before the package install; S3 checks the token only when a request starts.
    """
    import hashlib
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor

    def fetch(item):
        relative, (url, digest) = item
        dest = REPO / 'benchmarks' / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix('.part')
        with urllib.request.urlopen(url, timeout=600) as response, part.open('wb') as stream:
            shutil.copyfileobj(response, stream, 16 << 20)
        h = hashlib.sha256()
        with part.open('rb') as stream:
            for block in iter(lambda: stream.read(16 << 20), b''):
                h.update(block)
        if h.hexdigest() != digest:
            part.unlink()
            raise ValueError(f'{relative}: SHA-256 mismatch')
        part.replace(dest)
        print('Database ready', relative, flush=True)

    with ThreadPoolExecutor(len(DATABASES)) as pool:
        list(pool.map(fetch, DATABASES.items()))
    progress(databases=sorted(DATABASES))


def main():
    WORK.mkdir(parents=True, exist_ok=True); OUT.mkdir(exist_ok=True)
    progress(experiments=EXPERIMENTS, smoke=SMOKE, bundle_sha256=BUNDLE_SHA256, expected_gpu=EXPECTED_GPU,
             serve_quantization=SERVE_QUANTIZATION)
    extract()
    sys.path.insert(0, str(REPO / 'scripts'))
    for source in ADAPTERS:
        (ADAPTER_DIR / source).mkdir(parents=True, exist_ok=True)
    if ADAPTERS:
        print('MINISTRAL_SFT_UPLOAD_ADAPTERS', ' '.join(ADAPTERS), flush=True)
    if DATABASES:
        fetch_databases()
    install()
    if not (MODEL_DIR / 'download_receipt.json').exists():
        run('download', '--model-dir', MODEL_DIR, log='download.log')
    print('MINISTRAL_SFT_READY', flush=True)
    for name in EXPERIMENTS:
        if (OUT / f'{name}.zip').exists():
            print('MINISTRAL_SFT_EXPERIMENT_DONE', name, '(already finished)', flush=True)
            continue
        experiment(name)
    print('MINISTRAL_SFT_ALL_DONE', flush=True)


try:
    main()
except BaseException as error:
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / 'error.json').write_text(json.dumps({'error_type': type(error).__name__, 'error': str(error)}))
    raise
