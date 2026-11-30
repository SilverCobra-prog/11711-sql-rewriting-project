"""Launch the GRPO run on one Colab A100: train (3 rewrites per prompt), merge, test pass, checkpoint.

Run using: uvx --from google-colab-cli python scripts/run_colab_grpo.py [--max-steps N] [--train-hours H]
Uses existing Colab compute units; never purchases a subscription or credits. The GPU is
released before any local evaluation. Pass --evaluate to benchmark locally afterwards; only
do so on the machine that measured the baselines in execution_profiled_fair.csv, since the
timing comparison carries those baseline timings.
"""
import argparse
import ast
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

from grpo_common import (ARTIFACT_PREFIX, EXPERIMENT, NUM_GENERATIONS, REWARD_VERSION, ROOT, SESSION, TASK_MANIFEST,
    TASKS, WORK_NAME, TEST_ANALYSES, file_bytes, read_jsonl)

WORK = ROOT / 'benchmarks/results' / WORK_NAME
CLI = ['uvx', '--from', 'google-colab-cli', 'colab', '--auth', 'oauth2']
PUBLIC = ROOT / 'benchmarks' / (ARTIFACT_PREFIX + '.status.json')
SCRIPTS = ('colab_zero_shot.py', 'colab_vllm_zero_shot.py', 'colab_grpo.py', 'grpo_common.py', 'grpo_vllm.py', 'grpo_explain.py', 'grpo_small_common.py',
           'colab_grpo_bootstrap.py', 'create_dataset_splits.py', 'sagemaker_zero_shot.py', 'benchmark_duckdb.py', 'blind_rewrite_pass.py', 'duckdb_compat.py',
           'execute_all_queries.py', 'query_diagnostics.py')


_FROZEN_BUNDLE = None


def bundle():
    """Committed bytes of every needed file (a CRLF Windows checkout is normalized back)."""
    tests = read_jsonl(ROOT / 'benchmarks/splits/v1/test.jsonl')
    paths = {Path('scripts') / name for name in SCRIPTS}
    paths.update(Path('duckrl/duckrl') / name for name in ('__init__.py', 'db.py', 'env.py'))
    paths.update(Path('benchmarks/splits/v1') / name for name in ('test.jsonl', 'summary.json', 'execution_tasks.jsonl'))
    paths.update(p.relative_to(ROOT) for p in (TASKS, TASK_MANIFEST))
    if TEST_ANALYSES.exists():
        from grpo_explain import load_test_inputs
        load_test_inputs(TEST_ANALYSES, tests)
        paths.add(TEST_ANALYSES.relative_to(ROOT))
    paths.update(Path('benchmarks') / row['source_path'] for row in tests)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for relative in sorted(paths):
            path = (ROOT / relative).resolve()
            if not path.is_relative_to(ROOT):
                raise ValueError('Source bundle path escapes repository')
            info = zipfile.ZipInfo(relative.as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, file_bytes(path))
    raw = stream.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


def status(**fields):
    previous = json.loads(PUBLIC.read_text()) if PUBLIC.exists() else {}
    PUBLIC.write_text(json.dumps({**previous, **fields, 'updated_utc': datetime.now(timezone.utc).isoformat()},
                                 indent=2) + '\n')


RUN_REMOTE = 'content/' + EXPERIMENT
# Files on the VM that prove a marker was reached, for when the output stream is lost
# (e.g. a local network blip): the kernel keeps running, so poll the VM instead.
REMOTE_EVIDENCE = {'GRPO_TRAINING_STARTING': [('content', 'grpo-train.log')],
                   'GRPO_TRAINING_FINISHED': [('content', 'grpo-adapter.zip')],
                   'GRPO_GENERATION_STARTING': [('content/grpo-merged', 'grpo_merge.json'),
                                                (RUN_REMOTE, 'requests.jsonl')]}


def remote_names(path):
    """Names in a VM directory; None if the session is gone; empty set if unknown right now."""
    try:
        sessions = subprocess.run(CLI + ['sessions'], cwd=ROOT, capture_output=True, text=True, timeout=120)
        if sessions.returncode == 0 and f'[{SESSION}]' not in sessions.stdout:
            return None
        listing = subprocess.run(CLI + ['ls', '-s', SESSION, path], cwd=ROOT, capture_output=True,
                                 text=True, timeout=120)
        return {line.strip().rstrip('/') for line in listing.stdout.splitlines()} if listing.returncode == 0 else set()
    except (OSError, subprocess.TimeoutExpired):
        return set()


PHASE_LOGS = {'GRPO_TRAINING_STARTING': ['/content/grpo-bootstrap-error.json'],
             'GRPO_TRAINING_FINISHED': ['/content/grpo-train.log'],
              'GRPO_GENERATION_STARTING': ['/content/grpo-merge.log']}


def failed_remotely(marker):
    """A detached phase whose log on the VM ends in a Python traceback has failed."""
    from colab_cli.common import state
    from colab_cli.contents import ContentsClient
    for remote in PHASE_LOGS[marker]:
        local = WORK / ('remote-' + remote.rsplit('/', 1)[1])
        try:
            ContentsClient(state.get_session(SESSION)).download(remote, str(local))
        except Exception:
            continue   # missing log or transient error: not proof of failure
        if remote.endswith('grpo-bootstrap-error.json') or 'Traceback (most recent call last)' in local.read_text(errors='replace'):
            return remote
    return None


def reached_remotely(marker):
    failed = failed_remotely(marker)
    if failed:
        raise RuntimeError(f'Colab phase failed on the VM; see {failed} (copy in {WORK})')
    found = []
    for directory, name in REMOTE_EVIDENCE[marker]:
        names = remote_names(directory)
        if names is None:
            raise RuntimeError(f'Colab session {SESSION} is gone')
        found.append(name in names)
    return all(found)


def wait_for(marker, process, log_path, seconds, phase):
    deadline = time.monotonic() + seconds; next_note = 0; next_poll = 0; detached = False
    while marker not in log_path.read_text(errors='replace'):
        ready = 'Session READY' in log_path.read_text(errors='replace') or process.poll() is not None
        if marker in REMOTE_EVIDENCE and ready and time.monotonic() >= next_poll:
            next_poll = time.monotonic() + 20
            if reached_remotely(marker):
                return
        if process.poll() is not None:
            if marker not in REMOTE_EVIDENCE:
                raise RuntimeError(f'Colab run ended during {phase}; inspect {log_path}')
            if not detached:
                print(f'Colab launcher finished or disconnected during {phase}; polling saved VM progress', flush=True)
                detached = True
            if reached_remotely(marker):
                if marker == 'GRPO_GENERATION_STARTING':
                    time.sleep(180)   # prepare finishes and the vLLM worker starts before the monitor looks
                return
            if time.monotonic() > deadline:
                raise TimeoutError(f'{phase} exceeded {seconds / 3600:.1f} h')
            time.sleep(60)
            continue
        if time.monotonic() > deadline:
            raise TimeoutError(f'{phase} exceeded {seconds / 3600:.1f} h')
        if time.monotonic() >= next_note:
            print(f'{phase}; output in {log_path}', flush=True); next_note = time.monotonic() + 300
        time.sleep(5)


def download_adapter():
    from colab_cli.common import state
    from colab_cli.contents import ContentsClient
    part = WORK / 'grpo-adapter.zip.part'
    ContentsClient(state.get_session(SESSION)).download('/content/grpo-adapter.zip', str(part))
    with zipfile.ZipFile(part) as archive:
        if archive.testzip() is not None:
            raise ValueError('Corrupt adapter transfer')
        receipt = json.loads(archive.read('grpo_training.json'))
    part.replace(WORK / 'grpo-adapter.zip')
    print(json.dumps({k: receipt[k] for k in ('optimizer_steps', 'train_seconds', 'adapter_sha256')}), flush=True)


def frozen_bundle():
    global _FROZEN_BUNDLE
    WORK.mkdir(parents=True, exist_ok=True)
    if _FROZEN_BUNDLE is None:
        raw, sha = bundle()
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for name in archive.namelist():
                if name.endswith('.py'):
                    ast.parse(archive.read(name).decode(), filename=name)
        _FROZEN_BUNDLE = raw, sha
        (WORK / 'source-bundle.zip').write_bytes(raw)
    return _FROZEN_BUNDLE


def main(args):
    if not args.train_only:
        from grpo_explain import load_test_inputs
        load_test_inputs(TEST_ANALYSES, read_jsonl(ROOT / 'benchmarks/splits/v1/test.jsonl'))
    raw, sha = frozen_bundle()
    bootstrap = WORK / 'bootstrap.py'
    bootstrap.write_text('BUNDLE_BASE64=' + repr(base64.b64encode(raw).decode()) +
        '\nBUNDLE_SHA256=' + repr(sha) + f'\nMAX_STEPS={args.max_steps!r}\nTRAIN_HOURS={args.train_hours!r}'
        f'\nTRAIN_ONLY={args.train_only!r}\nALLOW_NON_A100_TEST_PASS={args.allow_non_a100_test_pass!r}\n'
        f'\nVLLM_ROLLOUTS={args.vllm_rollouts!r}\nVLLM_PROBE={args.vllm_probe!r}\nVERIFICATION_WORKERS={args.verification_workers!r}\n'
        f'RUN_DIR={"/content/" + EXPERIMENT!r}\n' +
        zipfile.ZipFile(io.BytesIO(raw)).read('scripts/colab_grpo_bootstrap.py').decode(), newline='\n')
    launcher = WORK / 'launch_detached.py'
    launcher.write_text('''from pathlib import Path
import subprocess,sys,time,json
source = ''' + repr(bootstrap.read_text()) + '''
expected_gpu = ''' + repr(args.gpu) + '''
hardware = subprocess.check_output(['nvidia-smi', '--query-gpu=name,memory.total',
    '--format=csv,noheader'], text=True).strip()
if expected_gpu not in hardware:
    raise RuntimeError('Allocated GPU differs from requested GPU: ' + hardware)
Path('/content/grpo-hardware.json').write_text(json.dumps({'expected_gpu': expected_gpu, 'hardware': hardware}))
print('GRPO_ALLOCATED_GPU ' + hardware, flush=True)
Path('/content/grpo-bootstrap.py').write_text(source)
with Path('/content/grpo-bootstrap.log').open('a') as log:
    process = subprocess.Popen([sys.executable, '-u', '/content/grpo-bootstrap.py'],
        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
print('GRPO_DETACHED_BOOTSTRAP_STARTED', process.pid, flush=True)
# Supervise the real worker in the executing notebook cell. The worker remains
# independently recoverable if this output connection drops.
while process.poll() is None:
    time.sleep(5)
if process.returncode:
    raise RuntimeError('GRPO worker failed; inspect /content/grpo-bootstrap.log')
''', newline='\n')
    (WORK / 'launch.json').write_text(json.dumps({'session': SESSION, 'bundle_sha256': sha, 'gpu': args.gpu,
        'startup_limit_minutes': 30, 'max_steps': args.max_steps, 'train_hours': args.train_hours,
        'train_only': args.train_only,
        'training_and_merge_limit_hours': args.train_hours + 1.5, 'generation_limit_hours': 4}, indent=2) + '\n')
    status(status='preparing_' + args.gpu.lower(), gpu=args.gpu, experiment=EXPERIMENT, reward_version=REWARD_VERSION, queries=1121, unique_requests=1114,
           grpo_num_generations=NUM_GENERATIONS, max_steps=args.max_steps, train_hours=args.train_hours,
           bundle_sha256=sha, tasks_sha256=json.loads(TASK_MANIFEST.read_text())['tasks_sha256'])
    log_path = WORK / 'runtime.log'
    process = None
    try:
        with log_path.open('w') as log:
            process = subprocess.Popen(CLI + ['run', '--gpu', args.gpu, '--session', SESSION,
                '--keep', '--timeout', '0', str(launcher)], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
            wait_for('GRPO_TRAINING_STARTING', process, log_path, 1800, f'Preparing {args.gpu} runtime')
            status(status='training')
            wait_for('GRPO_TRAINING_FINISHED', process, log_path, (args.train_hours + 1) * 3600, 'GRPO training')
            # Download the adapter before the test pass: if the VM is lost later, it is not lost with it.
            for attempt in range(3):
                try:
                    download_adapter(); break
                except Exception as error:
                    print(f'Adapter download failed ({type(error).__name__}); retrying', flush=True)
                    if attempt == 2: raise
                    time.sleep(60)
            status(status='training_complete', adapter_downloaded=True)
            if args.train_only:
                status(status='training_pilot_complete')
                return
            wait_for('GRPO_GENERATION_STARTING', process, log_path, (args.train_hours + 1.5) * 3600,
                     'GRPO training and adapter merge')
            print('Test-pass generation started; starting checkpoint monitor', flush=True)
            monitor = subprocess.run([sys.executable, str(ROOT / 'scripts/monitor_colab_a100.py'),
                '--grpo', '--skip-drive', '--no-push', '--session', SESSION, '--max-hours', '4',
                *([] if args.evaluate else ['--skip-local-evaluation'])], cwd=ROOT)
            if monitor.returncode:
                raise RuntimeError('GRPO monitor/evaluation failed; checkpoints retained')
    except Exception as error:
        status(status='needs_attention', controller_error_type=type(error).__name__)
        raise
    finally:
        # The monitor normally releases the GPU; this also covers setup, training and merge failures.
        subprocess.run(CLI + ['stop', '-s', SESSION], cwd=ROOT)
        if process is not None and process.poll() is None:
            process.terminate()
    if args.train_only:
        print('GRPO training pilot complete; adapter and logs in ' + str(WORK / 'grpo-adapter.zip'), flush=True)
        return
    print('GRPO training and test pass complete' + (' with local evaluation' if args.evaluate else
          '; outputs in ' + str(WORK / 'downloaded-outputs')), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--max-steps', type=int, default=50, help='GRPO optimizer updates (4 prompts x 3 rewrites each)')
    parser.add_argument('--train-hours', type=float, default=2.5, help='Wall-clock training cap; the adapter so far is kept')
    parser.add_argument('--evaluate', action='store_true', help='Benchmark locally after the GPU is released')
    parser.add_argument('--vllm-rollouts', action='store_true')
    parser.add_argument('--vllm-probe', action='store_true')
    parser.add_argument('--verification-workers', type=int, default=2)
    parser.add_argument('--run-label', default='', help='Separate operator directory/session for a compatibility probe')
    parser.add_argument('--train-only', action='store_true',
                        help='Pilot: train, download the adapter and logs, release the GPU; no test pass')
    parser.add_argument('--gpu', choices=('A100', 'L4', 'H100'), default='A100',
                        help='Colab GPU; the test pass needs A100 (L4/H100 are for --train-only pilots)')
    parser.add_argument('--allow-non-a100-test-pass', action='store_true',
                        help='Run the test pass on an L4/H100 when no A100 is available')
    args = parser.parse_args()
    if args.run_label:
        if not args.run_label.replace('-', '').isalnum():
            parser.error('run label must contain only letters, digits, or hyphens')
        WORK = ROOT / ('benchmarks/results/colab-cli-a100-grpo-' + args.run_label)
        SESSION = 'qwen35-grpo3-' + args.run_label + '-a100'
        PUBLIC = ROOT / ('benchmarks/qwen35_9b_colab_grpo3_' + args.run_label.replace('-', '_') + '.status.json')
    if args.vllm_probe and not (args.vllm_rollouts and args.train_only and args.max_steps >= 2):
        parser.error('vLLM probe requires --vllm-rollouts --train-only and at least 2 steps')
    if args.gpu != 'A100' and not (args.train_only or args.allow_non_a100_test_pass):
        parser.error('the test pass must run on an A100 to match the zero-shot run; add --train-only '
                     'or --allow-non-a100-test-pass (the GPU is recorded per response)')
    if args.max_steps < 1 or not 0 < args.train_hours <= 6:
        parser.error('--max-steps must be positive and --train-hours in (0, 6]')
    for attempt in range(1, 4):
        try:
            main(args)
            break
        except Exception:
            log = WORK / 'runtime.log'
            text = log.read_text(errors='replace') if log.exists() else ''
            if attempt == 3 or 'Service Unavailable' not in text or 'Session READY' in text:
                raise
            # Retry allocation only; once a VM was ready, failures need inspection.
            (WORK / f'runtime.allocation-failure-{time.time_ns()}.log').write_text(text)
            print('Colab A100 allocation unavailable; retrying', flush=True)
            time.sleep(30)
