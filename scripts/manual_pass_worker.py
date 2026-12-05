# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Single serialized DuckDB worker for manual rewrite passes.

Run it in the background while you write rewrites. It does all DuckDB work one
job at a time so timings never compete with each other:

1. Measurement jobs first: <queue>/<query_index>.sql plus <query_index>.txt (the
   reasoning). Write the .sql first and the .txt last; a job starts only when both
   exist. Each job is measured with record_manual_rewrite.record() and the files
   move to <queue>/done/.
2. When no job is waiting, it prechecks the next query_index from <queue>/todo.txt
   (original vs itself; cached in <output>/precheck.jsonl).

One line per event goes to <queue>/worker.log (PRECHECK <index> <verdict>,
MEASURE <summary>). Create <queue>/STOP to stop after the current job.
On Windows it asks the OS not to idle-sleep while running (closing the lid still
sleeps the machine).

    uv run scripts/manual_pass_worker.py --queue <dir>
    # slow queries (benchmarks/manual_passes/batches/slow_over_5s.jsonl):
    uv run scripts/manual_pass_worker.py --queue <dir> --precheck-timeout 600 --equivalence-timeout 600 --timing-timeout 1200
"""
import argparse
from pathlib import Path
import sys
import time
import traceback
import types

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manual_pass_harness as h  # noqa: E402
import record_manual_rewrite as rmr  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--queue', type=Path, required=True, help='Work directory (jobs, todo.txt, worker.log)')
    parser.add_argument('--split', type=Path, default=h.BASE / 'splits/v6')
    parser.add_argument('--output', type=Path, default=h.BASE / 'manual_passes')
    parser.add_argument('--author', default='claude-code-manual')
    parser.add_argument('--max-tries', type=int, default=3)
    parser.add_argument('--memory-limit', default='12GB',
                        help="DuckDB memory limit per query (default 12GB; 'none' for unlimited)")
    parser.add_argument('--precheck-timeout', type=int, default=90,
                        help='Seconds for the original-vs-itself check (runs the original twice)')
    parser.add_argument('--equivalence-timeout', type=int, default=300,
                        help='Seconds for the rewrite equivalence check')
    parser.add_argument('--timing-timeout', type=int, default=300,
                        help='Seconds per timing round (12 executions: 2 warm-ups + 5 paired runs)')
    args = parser.parse_args()

    memory_limit = None if str(args.memory_limit).lower() == 'none' else args.memory_limit
    queue = args.queue; (queue / 'done').mkdir(parents=True, exist_ok=True)
    log_path, todo_path = queue / 'worker.log', queue / 'todo.txt'

    def log(line):
        with log_path.open('a', encoding='utf-8') as f:
            f.write(time.strftime('%H:%M:%S ') + line + '\n')

    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
        log('keep-awake requested')
    except Exception:
        pass

    def measure_args():
        return types.SimpleNamespace(split=args.split, output=args.output, author=args.author, threshold=1.1,
                                     repeats=5, threads=None, equivalence_timeout=args.equivalence_timeout, timing_timeout=args.timing_timeout,
                                     setup_timeout=120, allow_empty_results=False, max_tries=args.max_tries,
                                     memory_limit=memory_limit)

    rows = {r['query_index']: r for r in h.read_jsonl(args.split / 'silver.jsonl')}
    tasks = {r['query_index']: r for r in h.read_jsonl(args.split / 'execution_tasks.jsonl')}
    pre_args = types.SimpleNamespace(threads=None, setup_timeout=120, equivalence_timeout=args.precheck_timeout,
                                     allow_empty_results=False, memory_limit=memory_limit)
    log('worker started')
    while not (queue / 'STOP').exists():
        job = next(((int(t.stem), t.with_suffix('.sql'), t) for t in sorted(queue.glob('*.txt'), key=lambda p: p.stat().st_mtime)
                    if t.name != 'todo.txt' and t.stem.isdigit() and t.with_suffix('.sql').exists()), None)
        if job:
            index, sql, txt = job
            try:
                line = rmr.record(measure_args(), index, sql.read_text(encoding='utf-8'), txt.read_text(encoding='utf-8').strip())
            except Exception as error:
                line = f'[{index}] worker error: {error!r}'; traceback.print_exc()
            log('MEASURE ' + line)
            stamp = time.strftime('%Y%m%d%H%M%S')
            # Recreate done/ each time: OS temp cleanup can remove an empty directory mid-run.
            (queue / 'done').mkdir(parents=True, exist_ok=True)
            sql.rename(queue / 'done' / f'{index}-{stamp}.sql'); txt.rename(queue / 'done' / f'{index}-{stamp}.txt')
            continue
        todo = [l.strip() for l in todo_path.read_text().splitlines() if l.strip()] if todo_path.exists() else []
        if todo:
            index = int(todo[0])
            try:
                if index in rows:
                    row, task, original = h.load_job(rows[index], tasks)
                    v = h.Precheck(args.output / 'precheck.jsonl').check(row, task, original, h.Bench(pre_args))
                    log(f'PRECHECK {index} {v["verdict"]}')
                else:
                    log(f'PRECHECK {index} not_in_silver')
            except Exception as error:
                log(f'PRECHECK {index} error {error!r}')
            todo_path.write_text('\n'.join(todo[1:]) + ('\n' if len(todo) > 1 else ''))
            continue
        time.sleep(5)
    log('worker stopped')


if __name__ == '__main__':
    main()
