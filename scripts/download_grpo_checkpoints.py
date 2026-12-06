"""Mirror completed 200-query RL checkpoints and their exact query ledgers locally."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path, PurePosixPath
import time

ROOT = Path(__file__).resolve().parents[1]
RUN = 'ministral-base-iterative-grpo-golden-v3'
VOLUME = 'sql-rewriting-iterative-grpo-artifacts'


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + '.part')
    part.write_text(json.dumps(value, indent=2) + '\n')
    part.replace(path)


def poll(destination):
    import modal
    from modal.volume import FileEntryType
    volume = modal.Volume.from_name(VOLUME)
    status = destination / 'download_status.json'
    golden = [json.loads(l) for l in (ROOT / 'benchmarks/splits/v7/golden.jsonl').read_text().splitlines()]
    by_id = {r['query_index']: r for r in golden}
    entries = list(volume.iterdir('/' + RUN, recursive=True))
    markers = [e for e in entries if e.path.endswith('/completed_queries.json')]
    final_entry = next((e for e in entries if e.path == f'{RUN}/final_checkpoint.json'), None)
    final = json.loads(b''.join(volume.read_file(final_entry.path))) if final_entry else None
    final_count = final['completed_training_prompts'] if final else len(golden)
    if final:
        save(destination / 'final_checkpoint.json', final)
    downloaded = []
    for marker in sorted(markers, key=lambda e: int(PurePosixPath(e.path).parent.name.split('-')[-1])):
        meta = json.loads(b''.join(volume.read_file(marker.path)))
        count = meta['completed_training_prompts']
        if count % 200 and count != final_count:
            continue
        checkpoint = PurePosixPath(marker.path).parent
        target = destination / f'queries-{count:06d}'
        done = target / 'download_complete.json'
        if done.exists():
            downloaded.append(count); continue
        ids = meta['cumulative_query_indices']
        if ids != [r['query_index'] for r in golden[:count]]:
            raise ValueError('Checkpoint query ledger differs from the frozen golden order')
        remote_files = [e for e in entries if e.type == FileEntryType.FILE
                        and e.path.startswith(str(checkpoint) + '/')]
        names = {PurePosixPath(e.path).name for e in remote_files}
        required = {'adapter_model.safetensors', 'adapter_config.json', 'optimizer.pt',
                    'scheduler.pt', 'trainer_state.json'}
        if not required <= names:
            raise ValueError(f'Incomplete resumable checkpoint: {required - names}')
        files = []
        for entry in remote_files:
            relative = PurePosixPath(entry.path).relative_to(checkpoint)
            local = target / 'checkpoint' / str(relative)
            local.parent.mkdir(parents=True, exist_ok=True)
            if not local.exists() or local.stat().st_size != entry.size:
                part = local.with_suffix(local.suffix + '.part')
                with part.open('wb') as stream:
                    volume.read_file_into_fileobj(entry.path, stream)
                if part.stat().st_size != entry.size:
                    raise ValueError(f'Download size mismatch: {entry.path}')
                part.replace(local)
            with local.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            files.append({'path': str(local.relative_to(target)), 'bytes': entry.size, 'sha256': digest})
        save(target / 'trained_queries.json', {
            **meta,
            'queries_in_this_interval': [{k: by_id[i][k] for k in
                ('query_index', 'query_id', 'dataset', 'schema', 'input_sha256')}
                for i in meta['interval_query_indices']],
        })
        save(done, {'remote_checkpoint': str(checkpoint), 'files': files,
                    'downloaded_utc': datetime.now(timezone.utc).isoformat()})
        downloaded.append(count)
        print(f'Downloaded {count}-query checkpoint to {target}', flush=True)
    # Collect the final test report when it becomes available.
    report_path = f'{RUN}/test/evaluation_summary.json'
    report = next((e for e in entries if e.path == report_path), None)
    if report:
        save(destination / 'evaluation_summary.json', json.loads(b''.join(volume.read_file(report.path))))
    save(status, {'updated_utc': datetime.now(timezone.utc).isoformat(),
                  'run': RUN, 'downloaded_query_milestones': downloaded,
                  'final_training_query_count': final_count,
                  'training_checkpoint_downloaded': final_count in downloaded,
                  'complete': final_count in downloaded and report is not None})
    print(json.dumps({'downloaded_query_milestones': downloaded}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--local-dir', type=Path, default=ROOT / 'benchmarks/results' / (RUN + '-downloaded'))
    args = parser.parse_args()
    args.local_dir.mkdir(parents=True, exist_ok=True)
    with (args.local_dir / 'download.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        while True:
            state = args.local_dir / 'download_status.json'
            if state.exists() and json.loads(state.read_text()).get('complete'):
                return
            try:
                poll(args.local_dir)
            except Exception as error:
                save(args.local_dir / 'download_error.json', {
                    'updated_utc': datetime.now(timezone.utc).isoformat(), 'error': str(error)})
                print(f'Checkpoint download will retry: {error}', flush=True)
            if args.once:
                return
            time.sleep(60)


if __name__ == '__main__':
    main()
