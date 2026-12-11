"""Wait for individual validation reviews, benchmark them, then run up to 3 passes."""
import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import time

from benchmark_duckdb import BASE
from merge_manual_validation_reviews import merge


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=BASE / 'manual_validation/v1')
    parser.add_argument('--split-dir', type=Path, default=BASE / 'manual_validation/v1/split')
    parser.add_argument('--watch', action='store_true')
    args = parser.parse_args()
    rows = args.split_dir / 'train.jsonl'
    total = sum(1 for _ in rows.open())
    shared_lock = BASE / 'manual_training/v1/queue.lock'
    status_path = args.directory / 'run_status.json'

    def status(phase, **extra):
        status_path.write_text(json.dumps(dict(phase=phase, updated_unix=time.time(),
                                                reviewed=extra.pop('reviewed', None),
                                                total=total, **extra), indent=2) + '\n')

    try:
        while True:
            reviewed, missing = merge(args.directory)
            if missing:
                status('waiting_for_individual_validation_reviews', reviewed=reviewed)
                if not args.watch:
                    return
                time.sleep(30)
                continue
            lock = shared_lock.open('a')
            try:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    status('waiting_for_serial_queue_lock', reviewed=reviewed)
                    if not args.watch:
                        return
                    time.sleep(30)
                    continue
                status('benchmarking_validation_pass_1', reviewed=reviewed)
                subprocess.run([sys.executable, str(Path(__file__).with_name('benchmark_manual_validation.py')),
                                '--split-dir', str(args.split_dir), '--reviews',
                                str(args.directory / 'reviews.jsonl'), '--output', str(args.directory)],
                               check=True)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
                lock.close()
            status('starting_validation_passes_2_and_3', reviewed=reviewed)
            subprocess.run([sys.executable,
                            str(Path(__file__).with_name('run_manual_validation_multi_pass.py')),
                            '--split-dir', str(args.split_dir), '--directory', str(args.directory), '--watch'],
                           check=True)
            return
    except Exception as error:
        status('failed', error=str(error))
        raise


if __name__ == '__main__':
    main()
