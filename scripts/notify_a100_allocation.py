"""Notify this laptop's user when the existing retry controller confirms an A100."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import subprocess
import time


def notification(state):
    if state.get('gpu_allocated') and 'A100' in state.get('hardware', ''):
        if state['status'] == 'probe_complete_gpu_released':
            return 'A100 acquired', 'The A100 was allocated and the vLLM probe has completed. Check its results.'
        if state['status'].startswith('needs_attention'):
            return 'A100 acquired; probe needs attention', 'An A100 was confirmed, but the training probe stopped. Check the controller log.'
        return 'A100 acquired', 'An NVIDIA A100 is confirmed. The vLLM training probe is starting.'
    if state.get('status', '').startswith('needs_attention'):
        return 'A100 retries need attention', 'Allocation retries stopped before an A100 was confirmed. Check the controller log.'
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--status', type=Path, required=True)
    parser.add_argument('--work-dir', type=Path, required=True)
    args = parser.parse_args()
    args.work_dir.mkdir(parents=True, exist_ok=True)
    lock = (args.work_dir / 'notification.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    script = '''on run argv
display notification (item 2 of argv) with title (item 1 of argv) sound name "Glass"
end run'''
    while True:
        try:
            state = json.loads(args.status.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            time.sleep(5)
            continue
        alert = notification(state)
        if not alert and state.get('pid'):
            try:
                os.kill(state['pid'], 0)
            except ProcessLookupError:
                alert = ('A100 retries stopped', 'The allocation controller is no longer running. Check its log.')
        if alert:
            result = subprocess.run(['/usr/bin/osascript', '-e', script, *alert],
                capture_output=True, text=True)
            receipt = {'notification_requested_utc': datetime.now(timezone.utc).isoformat(),
                'title': alert[0], 'status': state.get('status'), 'controller_pid': state.get('pid'),
                'osascript_exit_code': result.returncode,
                'note': 'Desktop delivery depends on macOS notification settings.'}
            (args.work_dir / 'notification.json').write_text(json.dumps(receipt, indent=2) + '\n')
            print(json.dumps(receipt), flush=True)
            if result.returncode:
                raise RuntimeError('macOS notification request failed')
            return
        time.sleep(5)


if __name__ == '__main__':
    main()
