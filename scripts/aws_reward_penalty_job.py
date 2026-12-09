"""SageMaker job: three independent 25-step GRPO arms, managed S3 checkpoints."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'benchmarks/experiments/reward-penalty-pilot-20261208/config.json'


def main():
    started = time.monotonic()
    output = Path('/opt/ml/model')
    checkpoints = Path('/opt/ml/checkpoints')
    output.mkdir(parents=True, exist_ok=True)
    checkpoints.mkdir(parents=True, exist_ok=True)
    config = json.loads(CONFIG.read_text())
    if config['optimizer_steps_per_arm'] != 25 or config['training_queries'] != 100:
        raise ValueError('Only the approved 25-step, 100-query pilot may run')
    selected = os.environ.get('REWARD_PILOT_ARMS', '').split(',')
    selected = [name.strip() for name in selected if name.strip()]
    if selected:
        known = {arm['name'] for arm in config['arms']}
        if len(set(selected)) != len(selected) or not set(selected) <= known:
            raise ValueError('Invalid or duplicate assigned pilot arms')
        config['arms'] = [arm for arm in config['arms'] if arm['name'] in selected]
    # Avoid old DLC vision/audio extensions linked against a different torch ABI.
    subprocess.run([sys.executable, '-m', 'pip', 'uninstall', '-y',
                    'torchvision', 'torchaudio', 'torchtext', 'flash-attn'], check=True)
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--upgrade',
                    'torch==2.14.0', 'transformers==5.22.2', 'trl==1.18.2', 'peft==0.21.3',
                    'vllm==0.34.0', 'duckdb==1.4.3', 'datasets', 'accelerate', 'safetensors',
                    'huggingface_hub', 'pillow'], check=True)
    os.environ.update(PYTHONPATH=f'{ROOT}/scripts:{ROOT}/duckrl', HF_HOME='/opt/ml/hf-cache',
                      TOKENIZERS_PARALLELISM='false', OMP_NUM_THREADS='2',
                      PYTORCH_CUDA_ALLOC_CONF='expandable_segments:True')
    if not Path('/golden').exists():
        Path('/golden').symlink_to('/opt/ml/input/data/golden', target_is_directory=True)
    import torch
    gpu_count = int(os.environ.get('REWARD_PILOT_GPUS', '2'))
    rollout_backend = os.environ.get('REWARD_PILOT_BACKEND', 'vllm')
    if rollout_backend not in ('vllm', 'transformers'):
        raise ValueError('Unknown rollout backend')
    if gpu_count not in (1, 2, 4, 8) or torch.cuda.device_count() != gpu_count:
        raise ValueError(f'Expected {gpu_count} GPUs, found {torch.cuda.device_count()}')
    from huggingface_hub import snapshot_download
    sys.path.insert(0, str(ROOT / 'scripts'))
    from ministral_sft_common import DOWNLOAD_IGNORE
    snapshot_download(config['base_model'], revision=config['base_revision'], ignore_patterns=DOWNLOAD_IGNORE)
    shutil.copy2(CONFIG, output / 'experiment_config.json')
    shutil.copy2(CONFIG.parent / 'train.indices.json', output / 'train.indices.json')
    summaries = []
    for arm in config['arms']:
        name = arm['name']
        run_dir = checkpoints / name
        if run_dir.exists() and any(run_dir.iterdir()):
            raise ValueError(f'Refusing to overwrite or continue an existing arm: {run_dir}')
        from reward_pilot_resume import restore
        resume = restore(run_dir, name)
        (checkpoints / 'pilot_status.json').write_text(json.dumps(dict(
            phase='training', arm=name, same_plan_reward=arm['same_plan_reward'], completed_arms=len(summaries)), indent=2))
        print(f'PILOT_ARM_START {name} reward={arm["same_plan_reward"]}', flush=True)
        command = [sys.executable, '-m', 'torch.distributed.run', '--standalone', '--nnodes=1', f'--nproc-per-node={gpu_count}',
            str(ROOT / 'scripts/train_iterative_grpo.py'), '--max-steps', '25',
            '--golden-prepared-dir', '/golden', '--training-split', str(ROOT / 'benchmarks/splits/v8'),
            '--query-indices', str(CONFIG.parent / 'train.indices.json'),
            '--same-plan-penalty', str(arm['penalty_magnitude']), '--train-hours', '12',
            '--output-dir', str(run_dir), '--local-run-dir', '/tmp/reward-pilot-' + name,
            '--db-dir', '/tmp/reward-pilot-dbs-' + name,
            '--verification-timeout-s', '60', '--sql-wall-budget-s', '300', '--rollout-backend', rollout_backend]
        if os.environ.get('REWARD_PILOT_GENERATION_BATCH'):
            command += ['--rollout-generation-batch-size', os.environ['REWARD_PILOT_GENERATION_BATCH']]
        if resume:
            command += ['--resume-from-checkpoint', str(resume)]
        subprocess.run(command, cwd=ROOT, check=True)
        receipt = json.loads((run_dir / 'grpo_training.json').read_text())
        if receipt['optimizer_steps'] != 25 or receipt['golden_queries'] != 100:
            raise ValueError('Incomplete pilot arm; it must not be presented as a completed experiment')
        destination = output / name
        shutil.copytree(run_dir / 'adapter', destination / 'adapter')
        for path in run_dir.glob('*.json*'):
            shutil.copy2(path, destination / path.name)
        from report_reward_penalty_pilot import report
        report(output)
        summaries.append(dict(name=name, same_plan_reward=arm['same_plan_reward'],
                              steps=25, queries=100, train_seconds=receipt['train_seconds']))
        (output / 'pilot_summary.json').write_text(json.dumps(dict(
            completed_arms=summaries, seconds=time.monotonic() - started), indent=2) + '\n')
        print(f'PILOT_ARM_COMPLETE {name}', flush=True)
    (checkpoints / 'pilot_status.json').write_text(json.dumps(dict(
        phase='complete', completed_arms=len(summaries), assigned_arms=[arm['name'] for arm in config['arms']]), indent=2))
    print(f'PILOT_COMPLETE {len(summaries)} assigned penalties finished 25 updates', flush=True)


if __name__ == '__main__':
    main()
