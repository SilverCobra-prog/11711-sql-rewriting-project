"""Automatically evaluate the final GRPO adapter on the frozen 271-query v7 test set."""
from pathlib import Path
import modal

ROOT = Path(__file__).resolve().parents[1]
REMOTE = '/root/project'
RUN = '/artifacts/ministral-sftall-iterative-grpo-golden-v1'
app = modal.App('sql-rewriting-grpo-test')
artifacts = modal.Volume.from_name('sql-rewriting-iterative-grpo-artifacts')
cache = modal.Volume.from_name('sql-rewriting-hf-cache')


def add_code(image):
    return (image.env({'PYTHONPATH': f'{REMOTE}/scripts',
                      'HF_HOME': '/root/.cache/huggingface'})
            .add_local_dir(str(ROOT / 'scripts'), remote_path=f'{REMOTE}/scripts')
            .add_local_dir(str(ROOT / 'benchmarks/splits/v7'),
                           remote_path=f'{REMOTE}/benchmarks/splits/v7'))


cpu_image = add_code(modal.Image.debian_slim(python_version='3.12').uv_pip_install('duckdb==1.4.3'))
for relative in ('dsb/data/dsb-sf1.duckdb', 'job/data/job.duckdb',
                 'tpcds/data/tpcds-sf0.01.duckdb', 'tpch/data/tpch-sf0.01.duckdb'):
    cpu_image = cpu_image.add_local_file(str(ROOT / 'benchmarks' / relative),
                                        remote_path=f'{REMOTE}/benchmarks/{relative}')
gpu_image = add_code(modal.Image.debian_slim(python_version='3.12').uv_pip_install(
    'vllm==0.34.0', 'torch==2.14.0', 'transformers==5.22.2', 'peft==0.21.3'))


@app.function(image=gpu_image, gpu='A100-80GB', cpu=8, memory=65536,
              timeout=6 * 3600, volumes={'/artifacts': artifacts, '/root/.cache/huggingface': cache})
def generate():
    import json
    import subprocess
    import sys
    from huggingface_hub import snapshot_download
    sys.path.insert(0, f'{REMOTE}/scripts')
    import ministral_sft_common as common
    artifacts.reload()
    receipt = json.loads(Path(RUN, 'grpo_training.json').read_text())
    if receipt['optimizer_steps'] < 1:
        raise ValueError('Refusing to evaluate an adapter with no completed RL updates')
    tests = common.read_jsonl(Path(REMOTE, 'benchmarks/splits/v7/test.jsonl'))
    assert len(tests) == 271 and all(r['dataset'] != 'effi_sql' for r in tests)
    out = Path(RUN, 'test/rl'); out.mkdir(parents=True, exist_ok=True)
    eval_path = out / 'eval_test271.jsonl'
    common.write_jsonl(eval_path, tests)
    base = snapshot_download(common.MODEL, revision=common.REVISION,
                             ignore_patterns=common.DOWNLOAD_IGNORE)
    merged = '/tmp/ministral-rl-merged'
    script = f'{REMOTE}/scripts/colab_ministral_sft.py'
    subprocess.run([sys.executable, script, 'merge', '--model-dir', base,
                    '--adapter', f'{RUN}/adapter', '--out', merged], check=True)
    subprocess.run([sys.executable, script, 'generate', '--model-dir', merged,
                    '--eval', str(eval_path), '--out', str(out / 'responses.jsonl')], check=True)
    artifacts.commit()
    cache.commit()


@app.function(image=cpu_image, cpu=4, memory=16384, timeout=24 * 3600,
              volumes={'/artifacts': artifacts})
def benchmark():
    import subprocess
    import sys
    artifacts.reload()
    subprocess.run([sys.executable, f'{REMOTE}/scripts/evaluate_ministral_sft.py',
                    '--results', f'{RUN}/test', '--experiments', 'rl', '--threads', '2'],
                   cwd=REMOTE, check=True)
    artifacts.commit()
    return Path(RUN, 'test/evaluation_summary.json').read_text()


@app.function(image=cpu_image, timeout=24 * 3600, volumes={'/artifacts': artifacts})
def after_training():
    """Wait on CPU; allocate an evaluation GPU only after the final adapter exists."""
    import json
    import time
    receipt = Path(RUN, 'grpo_training.json')
    deadline = time.monotonic() + 23 * 3600
    while time.monotonic() < deadline:
        artifacts.reload()
        if receipt.exists() and Path(RUN, 'adapter/adapter_model.safetensors').exists():
            print('Training completed; generating one greedy rewrite per v7 test query.', flush=True)
            generate.remote()
            summary = benchmark.remote()
            print(summary, flush=True)
            return summary
        time.sleep(30)
    call = after_training.spawn()
    print(f'Training still active; continuing final-evaluation wait in {call.object_id}', flush=True)
    return 'continued waiting for full golden completion'


@app.local_entrypoint()
def main():
    print(after_training.remote())
