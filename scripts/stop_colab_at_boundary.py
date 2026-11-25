"""Linux-only transition helper: stop the old generator after a saved response.

Watches atomic progress-file replacements, freezes the worker, and checks that
no active attempt remains before terminating it. A missed boundary is resumed.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import select
import signal
import struct
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--work-dir', type=Path, required=True)
    args = parser.parse_args(); run = args.work_dir.resolve()
    command = Path(f'/proc/{args.pid}/cmdline').read_bytes().split(b'\0')
    if not any(v.endswith(b'/colab_zero_shot.py') for v in command) or b'generate' not in command or str(run).encode() not in command:
        raise ValueError('PID is not the old generator for the requested run')
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_CLOEXEC)
    if fd < 0: raise OSError(ctypes.get_errno(), 'inotify_init1')
    if libc.inotify_add_watch(fd, str(run).encode(), 0x80) < 0:
        raise OSError(ctypes.get_errno(), 'inotify_add_watch')
    try: os.nice(-10)
    except PermissionError: pass
    # Only the old A100 session can be active here; earlier interrupted T4
    # records remain explicit and are ignored when testing for an idle boundary.
    frozen = False
    try:
        for _ in range(8):
            deadline = time.monotonic() + 600
            boundary = False
            while time.monotonic() < deadline and not boundary:
                if not select.select([fd], [], [], min(10, deadline - time.monotonic()))[0]: continue
                data = os.read(fd, 65536); offset = 0
                while offset + 16 <= len(data):
                    _, mask, _, length = struct.unpack_from('iIII', data, offset)
                    name = data[offset + 16:offset + 16 + length].split(b'\0', 1)[0]
                    offset += 16 + length
                    if mask & 0x80 and name == b'generation_progress.json': boundary = True
            if not boundary: raise TimeoutError('No saved query boundary within ten minutes')
            os.kill(args.pid, signal.SIGSTOP); frozen = True
            for _ in range(100):
                status = Path(f'/proc/{args.pid}/status').read_text()
                if any(line.startswith('State:') and '\tT' in line for line in status.splitlines()): break
                time.sleep(0.001)
            else: raise RuntimeError('Worker did not stop')
            rows = [json.loads(p.read_text()) for p in (run / 'responses').glob('*.json')]
            active = [r for r in rows if r['status'] == 'generation_interrupted' and 'A100' in r.get('session', {}).get('gpu', '')]
            if active:
                os.kill(args.pid, signal.SIGCONT); frozen = False
                print('Missed boundary; continuing the existing attempt before trying again', flush=True)
                continue
            receipt = {'stopped_at_saved_boundary': True, 'preserved_attempts': len(rows),
                       'generated': sum(r['status'] == 'generated' for r in rows)}
            (run / 'vllm-transition.json').write_text(json.dumps(receipt, indent=2) + '\n')
            os.kill(args.pid, signal.SIGTERM); os.kill(args.pid, signal.SIGCONT)
            frozen = False
            print(json.dumps(receipt), flush=True)
            return
        raise RuntimeError('Could not catch an idle boundary; old worker remains running')
    finally:
        if frozen: os.kill(args.pid, signal.SIGCONT)
        os.close(fd)


if __name__ == '__main__': main()
