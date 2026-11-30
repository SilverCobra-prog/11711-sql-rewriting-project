"""Retry unallocated Colab A100 requests until one succeeds, then run one probe.

Retries only HTTP 503 allocation failures before any runtime reached READY.
Never retries training failures or buys credits. Stop with Ctrl-C.
"""
from argparse import Namespace
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import threading
import time

import run_colab_grpo as controller

WORK = controller.ROOT / 'benchmarks/results/colab-cli-a100-grpo-vllm-probe'
PUBLIC = controller.ROOT / 'benchmarks/qwen35_9b_colab_grpo3_v3_a100_retry.status.json'
MAIN = WORK.resolve().parents[2]  # follow a shared results symlink back to the main workspace


def now():
    return datetime.now(timezone.utc)


def allocation_retryable(text):
    return 'Service Unavailable' in text and 'Session READY' not in text


def publish(value):
    value = {**value, 'updated_utc': now().isoformat()}
    paths = [WORK / 'allocation-retry.status.json', PUBLIC]
    mirror = MAIN / 'benchmarks' / PUBLIC.name
    if MAIN.exists() and mirror != PUBLIC:
        paths.append(mirror)
    for path in paths:
        temporary = path.with_suffix(path.suffix + '.part')
        temporary.write_text(json.dumps(value, indent=2) + '\n')
        temporary.replace(path)


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    lock = (WORK / 'allocation-retry.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    controller.WORK = WORK
    controller.SESSION = 'qwen35-grpo3-vllm-probe-a100'
    controller.PUBLIC = controller.ROOT / 'benchmarks/qwen35_9b_colab_grpo3_vllm_probe.status.json'
    raw, source_sha = controller.frozen_bundle()  # Validate ONCE, before any allocation.
    args = Namespace(gpu='A100', max_steps=2, train_hours=1.0, train_only=True,
        allow_non_a100_test_pass=False, evaluate=False, vllm_rollouts=True,
        vllm_probe=True, verification_workers=2)
    awake = None
    if Path('/usr/bin/caffeinate').exists():
        awake = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())])
    try:
        for attempt in __import__('itertools').count(1):
            archive = WORK / 'allocation-history' / now().strftime('%Y%m%dT%H%M%S%fZ')
            archive.mkdir(parents=True)
            for name in ('runtime.log', 'launch.json', 'grpo-hardware.json'):
                old = WORK / name
                if old.exists():
                    shutil.copy2(old, archive / name)
            (WORK / 'runtime.log').write_text('')
            (WORK / 'grpo-hardware.json').unlink(missing_ok=True)
            state = {'status': 'requesting_a100', 'attempt': attempt, 'pid': os.getpid(),
                'gpu_allocated': False, 'source_bundle_sha256': source_sha,
                'probe_updates': 2, 'max_parallel_verification_workers': 2}
            publish(state)
            print(f'A100 allocation attempt {attempt}', flush=True)
            finished = threading.Event()
            def watch():
                while not finished.wait(5):
                    text = (WORK / 'runtime.log').read_text(errors='replace')
                    marker = 'GRPO_ALLOCATED_GPU '
                    if marker in text:
                        hardware = text.split(marker, 1)[1].splitlines()[0]
                        state.update(status='a100_allocated_running_probe', gpu_allocated=True,
                            hardware=hardware, allocated_utc=now().isoformat())
                        publish(state)
                        print('Confirmed allocated hardware: ' + hardware, flush=True)
                        return
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            failure = None
            try:
                controller.main(args)
            except Exception as error:
                failure = error
            finally:
                finished.set()
                watcher.join()
            if failure is None:
                publish({**state, 'status': 'probe_complete_gpu_released', 'gpu_released': True})
                print('A100 probe complete; GPU released', flush=True)
                return
            text = (WORK / 'runtime.log').read_text(errors='replace')
            marker = 'GRPO_ALLOCATED_GPU '
            if marker in text and not state['gpu_allocated']:
                state.update(gpu_allocated=True, hardware=text.split(marker, 1)[1].splitlines()[0])
            if not allocation_retryable(text):
                publish({**state, 'status': 'needs_attention_after_allocation' if 'Session READY' in text
                    else 'needs_attention', 'error_type': type(failure).__name__})
                raise RuntimeError('Probe stopped for inspection; see controller/runtime logs') from None
            # No VM was assigned: waiting does not hold paid GPU resources.
            delay = min(600, 120 * 2 ** min(attempt - 1, 3)) + random.uniform(0, 20)
            next_try = now() + timedelta(seconds=delay)
            publish({**state, 'status': 'waiting_to_retry_a100', 'last_error': 'HTTP 503 Service Unavailable',
                'next_attempt_utc': next_try.isoformat(), 'backoff_seconds': round(delay)})
            print(f'A100 unavailable; next allocation request in {round(delay)} seconds', flush=True)
            while now() < next_try:
                time.sleep(min(20, max(0, (next_try - now()).total_seconds())))
    finally:
        if awake is not None:
            awake.terminate()


if __name__ == '__main__':
    main()
