"""Run the Ministral 3 14B Effi-SQL SFT experiments on one Colab A100 via the Colab CLI.

    uvx --from google-colab-cli python scripts/run_colab_ministral_sft.py --smoke      # ~1 h check
    uvx --from google-colab-cli python scripts/run_colab_ministral_sft.py              # base, sft150, sftall

Uses existing Colab compute units (never buys any). Launches the job detached on the VM,
downloads each experiment's zip to benchmarks/results/ministral-effi-sft[-smoke]/ as soon
as it is ready, and always stops the session at the end (or on any error). Rerunning
skips experiments whose zip is already downloaded. Evaluate afterwards with
scripts/evaluate_ministral_sft.py.

Validation of the already-trained adapters (no retraining; uploads them from --adapters-dir):
    uvx --from google-colab-cli python scripts/run_colab_ministral_sft.py --gpu L4 \
        --experiments val_base,val_sft150,val_sftall
"""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ministral_sft_common as common  # noqa: E402

ROOT = common.ROOT
CLI = ['uvx', '--from', 'google-colab-cli', 'colab', '--auth', 'oauth2']
FILES = ['scripts/ministral_sft_common.py', 'scripts/colab_ministral_sft.py',
         'scripts/colab_ministral_sft_bootstrap.py', 'scripts/blind_rewrite_pass.py',
         'scripts/ministral_grpo.py', 'duckrl/duckrl/__init__.py', 'duckrl/duckrl/env.py', 'duckrl/duckrl/db.py',
         # tool-loop evaluation (ministral_toolloop_eval.py) and its fixture preparation
         'duckrl/duckrl/sql_budget.py', 'scripts/ministral_toolloop_eval.py', 'scripts/train_iterative_grpo.py',
         'scripts/grpo_common.py', 'scripts/grpo_golden.py', 'scripts/grpo_explain.py',
         'scripts/execute_all_queries.py', 'scripts/benchmark_duckdb.py', 'scripts/duckdb_compat.py',
         'scripts/query_diagnostics.py', 'benchmarks/data_sources.json', 'benchmarks/duckdb_compatibility.json',
         'benchmarks/splits/v8/validation.jsonl', 'benchmarks/splits/v8/execution_tasks.jsonl',
         # iterative GRPO training (train_iterative_grpo.py): reward settings, timeout hook, the
         # v7 golden manifest grpo_golden.load_tasks checks, and the training subset
         'scripts/colab_grpo.py', 'scripts/grpo_timeout_termination.py', 'scripts/create_dataset_splits.py', common.RL_QUERY_SET,
         *(f'benchmarks/splits/v7/{n}' for n in ('summary.json', 'golden.jsonl', 'train.jsonl', 'test.jsonl',
                                                 'validation.jsonl', 'execution_tasks.jsonl'))]
BUCKET = 'sql-rewriting-data-617847241307-use2-20261122'
# Colab accelerator -> a fragment of the name nvidia-smi reports, checked on the VM.
GPU_NAMES = {'A100': 'A100', 'L4': 'L4', 'H100': 'H100', 'G4': 'RTX PRO 6000'}


def bundle():
    paths = [ROOT / f for f in FILES] + sorted(common.DATA_DIR.glob('*.json*'))
    manifest = json.loads((common.DATA_DIR / 'manifest.json').read_text())
    for name, digest in manifest['files'].items():
        if common.sha256_file(common.DATA_DIR / name) != digest:
            raise ValueError(f'{name} differs from manifest.json; rebuild the data')
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            info = zipfile.ZipInfo(path.relative_to(ROOT).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes().replace(b'\r\n', b'\n'))
    raw = stream.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


class Controller:
    def __init__(self, args):
        self.args = args
        suffix = ('-smoke' if args.smoke else '') + ('' if args.gpu == 'A100' else '-' + args.gpu.lower())
        name = 'ministral-' + args.tag if args.tag else 'ministral-effi-sft'   # one session per tag
        self.session = name + suffix
        self.work = ROOT / 'benchmarks/results' / (name + suffix)
        self.work.mkdir(parents=True, exist_ok=True)
        self.log = self.work / 'runtime.log'
        self.status_path = self.work / 'status.json'
        self.serve_quantization = 'fp8' if args.gpu == 'L4' else 'none'
        # Iterative GRPO: BF16 training next to BF16 vLLM needs 80-96 GB (G4, H100); a 40 GB A100
        # trains QLoRA (NF4 base, vLLM in-flight 4-bit); a 24 GB L4 has room for neither.
        self.train_quantization = 'nf4' if args.gpu == 'A100' else 'none'
        if args.gpu == 'L4' and any(common.EXPERIMENTS[n].get('iterative_penalty') is not None
                                    for n in args.experiments):
            raise ValueError('iterative GRPO does not fit a 24 GB L4; use A100 (QLoRA), H100 or G4')
        self.adapters = {}   # source experiment -> {file name: sha256}, for experiments that reuse one
        for name in args.experiments:
            source = common.EXPERIMENTS[name].get('adapter')
            if source:
                folder = args.adapters_dir / source / 'adapter'
                files = sorted(p for p in folder.glob('*') if p.is_file())
                if not any(p.name == 'adapter_model.safetensors' for p in files):
                    raise FileNotFoundError(f'{name} needs the trained adapter in {folder}')
                self.adapters[source] = {p.name: common.sha256_file(p) for p in files}

    @staticmethod
    def upload_file(client, local, remote, chunk_bytes=16 << 20):
        """Jupyter chunked upload: chunk 1 creates (overwrites) the file, later chunks append and
        -1 marks the last. The CLI's own upload sends a whole file as one request, too large for
        a 244 MB adapter. The VM checks every file's SHA-256 afterwards."""
        size = Path(local).stat().st_size
        with open(local, 'rb') as stream:
            number = 1
            while True:
                data = stream.read(chunk_bytes)
                last = stream.tell() >= size
                client._request('PUT', remote, json_data={
                    'name': remote.rsplit('/', 1)[-1], 'path': remote, 'type': 'file', 'format': 'base64',
                    'content': base64.b64encode(data).decode('ascii'),
                    'chunk': 1 if number == 1 else (-1 if last else number)})
                if last:
                    return
                number += 1

    def upload_adapters(self):
        client = self.client()
        for source, files in self.adapters.items():
            remote = f'/content/ministral-sft/adapters/{source}'
            for name in files:
                for attempt in range(3):
                    try:
                        self.upload_file(client, self.args.adapters_dir / source / 'adapter' / name, f'{remote}/{name}')
                        break
                    except Exception as error:
                        if attempt == 2:
                            raise
                        print(f'upload of {source}/{name} failed ({error}); retrying', flush=True)
                        time.sleep(30)
            marker = self.work / 'UPLOAD_DONE'
            marker.write_text('ok\n')
            client.upload(str(marker), f'{remote}/UPLOAD_DONE')
            print(f'Uploaded adapter {source} ({len(files)} files)', flush=True)

    def status(self, **fields):
        previous = json.loads(self.status_path.read_text()) if self.status_path.exists() else {}
        self.status_path.write_text(json.dumps({**previous, **fields,
            'updated_utc': datetime.now(timezone.utc).isoformat()}, indent=2) + '\n')

    def client(self):
        from colab_cli.common import state
        from colab_cli.contents import ContentsClient
        return ContentsClient(state.get_session(self.session))

    def remote_names(self, path):
        """Names in a VM folder; None if the session is gone; empty set if unknown right now."""
        try:
            sessions = subprocess.run(CLI + ['sessions'], cwd=ROOT, capture_output=True, text=True, timeout=120)
            if sessions.returncode == 0 and f'[{self.session}]' not in sessions.stdout:
                return None
            listing = subprocess.run(CLI + ['ls', '-s', self.session, path], cwd=ROOT,
                                     capture_output=True, text=True, timeout=120)
            return {l.strip().rstrip('/') for l in listing.stdout.splitlines()} if listing.returncode == 0 else set()
        except (OSError, subprocess.TimeoutExpired):
            return set()

    def fetch(self, remote, local):
        part = local.with_name(local.name + '.part')
        self.client().download(remote, str(part))
        part.replace(local)

    def download_experiment(self, name):
        local = self.work / f'{name}.zip'
        for attempt in range(3):
            try:
                self.fetch(f'/content/ministral-sft/out/{name}.zip', local)
                with zipfile.ZipFile(local) as archive:
                    if archive.testzip() is not None:
                        raise ValueError('corrupt zip')
                    archive.extractall(self.work / name)
                print(f'Downloaded {name} -> {self.work / name}', flush=True)
                return
            except Exception as error:
                print(f'{name} download failed ({type(error).__name__}: {error}); retrying', flush=True)
                time.sleep(30)
        raise RuntimeError(f'Could not download {name}.zip')

    def remote_error(self):
        names = self.remote_names('content/ministral-sft')
        if names is None:
            raise RuntimeError(f'Colab session {self.session} is gone')
        if 'error.json' in names:
            local = self.work / 'remote-error.json'
            self.fetch('/content/ministral-sft/error.json', local)
            for log in [f'{n}.log' for n in self.args.experiments] + ['download.log']:
                if log in names:
                    try:
                        self.fetch('/content/ministral-sft/' + log, self.work / ('remote-' + log))
                    except Exception:
                        pass
            raise RuntimeError('Colab job failed: ' + local.read_text())
        return names

    def databases(self):
        """{benchmarks-relative path: (presigned URL, local SHA-256)} for the tool-loop experiments."""
        specs = [common.EXPERIMENTS[n] for n in self.args.experiments]
        if not any(s.get('toolloop') or s.get('iterative_penalty') is not None for s in specs):
            return {}
        split = ROOT / 'benchmarks/splits/v8'
        wanted = {r['query_index'] for path in {common.EVAL_FILES[k] for s in specs if s.get('toolloop')
                  for k in s['eval']} for r in common.read_jsonl(common.DATA_DIR / path)}
        if any(s.get('iterative_penalty') is not None for s in specs):   # GRPO training databases
            wanted |= {r['query_index'] for r in common.read_jsonl(ROOT / common.RL_QUERY_SET)}
        paths = sorted({t['database'] for t in common.read_jsonl(split / 'execution_tasks.jsonl')
                        if t['query_index'] in wanted and t['database'] != ':memory:'})
        found = {}
        for relative in paths:
            url = subprocess.run(['aws', 's3', 'presign', f's3://{BUCKET}/datasets/v1/benchmarks/{relative}',
                                  '--expires-in', '43200', '--region', 'us-east-2', '--profile', self.args.aws_profile],
                                 capture_output=True, text=True, check=True).stdout.strip()
            found[relative] = (url, common.sha256_file(ROOT / 'benchmarks' / relative))
        return found

    def launcher(self, raw, sha):
        source = (f'BUNDLE_BASE64={base64.b64encode(raw).decode()!r}\nBUNDLE_SHA256={sha!r}\n'
                  f'EXPERIMENTS={self.args.experiments!r}\nSMOKE={self.args.smoke!r}\n'
                  f'EXPECTED_GPU={GPU_NAMES[self.args.gpu]!r}\nSERVE_QUANTIZATION={self.serve_quantization!r}\n'
                  f'TRAIN_QUANTIZATION={self.train_quantization!r}\n'
                  f'ADAPTERS={self.adapters!r}\nDATABASES={self.databases()!r}\n' +
                  (ROOT / 'scripts/colab_ministral_sft_bootstrap.py').read_text(encoding='utf-8'))
        path = self.work / 'launch_detached.py'
        path.write_text('''from pathlib import Path
import subprocess, sys, time
Path('/content/ministral-sft').mkdir(parents=True, exist_ok=True)
Path('/content/ministral-sft-bootstrap.py').write_text(''' + repr(source) + ''')
log = open('/content/ministral-sft/bootstrap.log', 'a')
process = subprocess.Popen([sys.executable, '-u', '/content/ministral-sft-bootstrap.py'],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
print('MINISTRAL_SFT_STARTED', process.pid, flush=True)
for line in process.stdout:   # mirrored to the controller; the job survives a dropped stream
    print(line, end='', flush=True); log.write(line); log.flush()
if process.wait():
    raise RuntimeError('Ministral SFT job failed; see /content/ministral-sft/bootstrap.log')
''', encoding='utf-8', newline='\n')
        return path

    def run(self):
        raw, sha = bundle()
        (self.work / 'source-bundle.zip').write_bytes(raw)
        pending = [n for n in self.args.experiments if not (self.work / f'{n}.zip').exists()]
        if not pending:
            print('Every experiment is already downloaded', flush=True); return
        launcher = self.launcher(raw, sha)
        if self.log.exists():   # markers from an earlier attempt must not be read as this one's
            self.log.replace(self.work / f'runtime-{time.strftime("%Y%m%d-%H%M%S")}.log')
        if self.args.dry_run:
            print(f'Dry run: bundle {sha} ({len(raw):,} bytes), launcher {launcher}; experiments {pending}', flush=True)
            return
        self.status_path.write_text('{}')   # fields from an earlier attempt must not carry over
        self.status(status='allocating', gpu=self.args.gpu, serve_quantization=self.serve_quantization, experiments=self.args.experiments, smoke=self.args.smoke,
                    bundle_sha256=sha, session=self.session)
        process = None
        deadline = time.monotonic() + self.args.max_hours * 3600
        try:
            with self.log.open('a') as log:
                process = subprocess.Popen(CLI + ['run', '--gpu', self.args.gpu, '--session', self.session, '--keep',
                                                  '--timeout', '0', str(launcher)],
                                           cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                           env={**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1'})
                next_poll = time.monotonic() + 120
                uploaded = not self.adapters
                while pending:
                    if time.monotonic() > deadline:
                        raise TimeoutError(f'Exceeded {self.args.max_hours} h')
                    text = self.log.read_text(errors='replace')
                    if 'MINISTRAL_SFT_STARTED' in text and 'started' not in json.loads(self.status_path.read_text()):
                        self.status(status='running', started=True)
                    if not uploaded and 'MINISTRAL_SFT_UPLOAD_ADAPTERS' in text:
                        self.status(adapters='uploading')
                        self.upload_adapters(); uploaded = True
                        self.status(adapters='uploaded')
                    for name in list(pending):
                        if f'MINISTRAL_SFT_EXPERIMENT_DONE {name}' in text:
                            self.download_experiment(name); pending.remove(name)
                            self.status(**{name: 'downloaded'})
                    started = 'MINISTRAL_SFT_STARTED' in text or 'Session READY' in text
                    if pending and (process.poll() is not None or time.monotonic() >= next_poll) and started:
                        next_poll = time.monotonic() + 120
                        names = self.remote_error()
                        done = self.remote_names('content/ministral-sft/out') or set()
                        for name in list(pending):
                            if f'{name}.zip' in done:
                                self.download_experiment(name); pending.remove(name)
                                self.status(**{name: 'downloaded'})
                        if process.poll() is not None and pending and not names:
                            raise RuntimeError(f'Launcher exited before the job started; see {self.log}')
                    elif process.poll() is not None and not started:
                        raise RuntimeError(f'Colab run ended before the job started; see {self.log}')
                    time.sleep(15)
            self.status(status='complete')
            print('All experiments downloaded to', self.work, flush=True)
        except Exception as error:
            self.status(status='needs_attention', error=f'{type(error).__name__}: {error}')
            raise
        finally:
            subprocess.run(CLI + ['stop', '-s', self.session], cwd=ROOT)
            if process is not None and process.poll() is None:
                process.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--experiments', default='base,sft150,sftall',
                        help='comma-separated subset of ' + ','.join(common.EXPERIMENTS))
    parser.add_argument('--smoke', action='store_true',
                        help='2 training steps on 16 examples and 4 queries per eval set, for base and sft150')
    parser.add_argument('--max-hours', type=float, default=6.0, help='give up and stop the session after this')
    parser.add_argument('--gpu', choices=tuple(GPU_NAMES), default='A100',
                        help='A100/H100/G4 serve in BF16; L4 (24 GB) serves every experiment with FP8 weights. '
                             'Iterative GRPO (rl100_*) trains BF16 next to vLLM on G4 (RTX PRO 6000, 96 GB, as in '
                             'the original 8-GPU run) or H100, and QLoRA (NF4) on a 40 GB A100')
    parser.add_argument('--tag', help='separate Colab session and results folder (benchmarks/results/ministral-<tag>[-smoke][-l4]); '
                        'lets several runs go in parallel, e.g. one GRPO reward variant each')
    parser.add_argument('--adapters-dir', type=Path, default=ROOT / 'benchmarks/results/ministral-effi-sft-l4',
                        help='where <experiment>/adapter/ holds adapters reused by val_* experiments')
    parser.add_argument('--aws-profile', default='sqlrw3', help='AWS profile that can read the benchmark databases')
    parser.add_argument('--dry-run', action='store_true', help='build the bundle and launcher only; no Colab')
    parser.add_argument('--allocation-retries', type=int, default=8,
                        help='retries when Colab has no A100 (HTTP 503); waits 2-10 min between, no units used')
    args = parser.parse_args()
    args.experiments = ['base', 'sft150'] if args.smoke and args.experiments == 'base,sft150,sftall' \
        else [e.strip() for e in args.experiments.split(',') if e.strip()]
    unknown = set(args.experiments) - set(common.EXPERIMENTS)
    if unknown:
        parser.error(f'unknown experiments {sorted(unknown)}')
    controller = Controller(args)
    for attempt in range(1, args.allocation_retries + 2):
        try:
            controller.run()
            return
        except Exception:
            text = controller.log.read_text(errors='replace') if controller.log.exists() else ''
            # Retry only while the job never started on a VM (the session is always stopped):
            # no GPU could be allocated, or the connection dropped while launching the job.
            no_gpu = 'HTTP 503' in text
            dropped = any(s in text for s in ('Connection was lost', 'ReadTimeout', 'Read timed out'))
            if attempt > args.allocation_retries or not (no_gpu or dropped) or 'MINISTRAL_SFT_STARTED' in text:
                raise
            wait = min(600, 120 * attempt)
            reason = f'No {args.gpu} available' if no_gpu else 'Connection to the VM dropped before the job started'
            print(f'{reason} (attempt {attempt}); retrying in {wait // 60} min', flush=True)
            time.sleep(wait)


if __name__ == '__main__':
    main()
