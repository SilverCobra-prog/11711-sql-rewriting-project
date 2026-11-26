"""Launch the authorized A100 three-shot pass, checkpoint, evaluate, and publish.

Run using: uvx --from google-colab-cli python scripts/run_colab_few_shot.py
Uses existing Colab compute units; never purchases a subscription or credits.
"""
import base64
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / 'benchmarks/results/colab-cli-a100-few-shot'
SESSION = 'qwen35-three-shot-a100'
CLI = ['uvx', '--from', 'google-colab-cli', 'colab', '--auth', 'oauth2']


def bundle():
    tests = [json.loads(line) for line in (ROOT / 'benchmarks/splits/v1/test.jsonl').read_text().splitlines()]
    paths = {Path('scripts') / name for name in (
        'colab_zero_shot.py', 'colab_few_shot.py', 'colab_vllm_zero_shot.py',
        'sagemaker_zero_shot.py', 'benchmark_duckdb.py', 'blind_rewrite_pass.py',
        'duckdb_compat.py', 'execute_all_queries.py', 'query_diagnostics.py')}
    paths.update(Path('benchmarks/splits/v1') / name for name in ('test.jsonl', 'summary.json', 'execution_tasks.jsonl'))
    paths.add(Path('benchmarks/few_shot/v1/examples.json'))
    paths.update(Path('benchmarks') / row['source_path'] for row in tests)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for relative in sorted(paths):
            path = (ROOT / relative).resolve()
            if not path.is_relative_to(ROOT):
                raise ValueError('Source bundle path escapes repository')
            archive.writestr(relative.as_posix(), path.read_bytes())
    raw = stream.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    raw, sha = bundle()
    bootstrap = WORK / 'bootstrap.py'
    bootstrap.write_text('BUNDLE_BASE64=' + repr(base64.b64encode(raw).decode()) +
        '\nBUNDLE_SHA256=' + repr(sha) + '\n' +
        (ROOT / 'scripts/colab_few_shot_bootstrap.py').read_text())
    (WORK / 'launch.json').write_text(json.dumps({'session': SESSION, 'bundle_sha256': sha,
        'startup_limit_minutes': 30, 'generation_limit_hours': 4, 'gpu': 'A100'}, indent=2) + '\n')
    log_path = WORK / 'runtime.log'
    process = None
    public = ROOT / 'benchmarks/qwen35_9b_colab_three_shot.status.json'
    public.write_text(json.dumps({'status': 'preparing_a100', 'experiment':
        'qwen35-9b-colab-nf4-three-shot-test-v1', 'queries': 1121, 'unique_requests': 1114,
        'shot_count': 3, 'saved_attempts': 0, 'bundle_sha256': sha,
        'updated_utc': datetime.now(timezone.utc).isoformat()}, indent=2) + '\n')
    try:
        with log_path.open('w') as log:
            process = subprocess.Popen(CLI + ['run', '--gpu', 'A100', '--session', SESSION,
                '--keep', '--timeout', '0', str(bootstrap)], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 1800
            next_update = 0
            while 'FEW_SHOT_GENERATION_STARTING' not in log_path.read_text():
                if process.poll() is not None:
                    raise RuntimeError('Colab setup ended before generation; inspect runtime.log')
                if time.monotonic() > deadline:
                    raise TimeoutError('A100 setup exceeded 30-minute limit')
                if time.monotonic() >= next_update:
                    print('Preparing A100 few-shot runtime; output in ' + str(log_path), flush=True)
                    next_update = time.monotonic() + 60
                time.sleep(5)
            print('A100 model generation startup reached; starting checkpoint monitor', flush=True)
            monitor = subprocess.run([sys.executable, str(ROOT / 'scripts/monitor_colab_a100.py'),
                '--few-shot', '--skip-drive', '--session', SESSION, '--max-hours', '4'], cwd=ROOT)
            if monitor.returncode:
                raise RuntimeError('Few-shot monitor/evaluation failed; checkpoints retained')
    except Exception as error:
        progress = json.loads(public.read_text()) if public.exists() else {}
        public.write_text(json.dumps({**progress, 'status': 'needs_attention',
            'controller_error_type': type(error).__name__,
            'updated_utc': datetime.now(timezone.utc).isoformat()}, indent=2) + '\n')
        raise
    finally:
        # The monitor normally releases the GPU before local benchmarking.
        # This fallback also runs on setup, model, checkpoint, or publish errors.
        subprocess.run(CLI + ['stop', '-s', SESSION], cwd=ROOT)
        if process is not None and process.poll() is None:
            process.terminate()
    print('Few-shot generation, benchmarking, equivalence and publication complete', flush=True)


if __name__ == '__main__':
    for attempt in range(1, 4):
        try:
            main()
            break
        except Exception:
            log = WORK / 'runtime.log'
            text = log.read_text() if log.exists() else ''
            if attempt == 3 or 'Service Unavailable' not in text or 'Session READY' in text:
                raise
            # Retry resource allocation only. Once a VM is ready, any failure
            # requires inspection rather than silently repeating model work.
            (WORK / f'runtime.allocation-failure-{time.time_ns()}.log').write_text(text)
            print('Colab A100 allocation unavailable; retrying without resending any model request', flush=True)
            time.sleep(30)
