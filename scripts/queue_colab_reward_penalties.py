"""Reuse available Colab A100 capacity for unfinished or interrupted pilot arms."""
import json
import subprocess
import time
from launch_reward_penalty_pilot import WORK
from parallel_reward_penalty_pilot import STATE, ARMS, ORIGINAL_PREFIX, objects

CLI = ['uvx', '--from', 'google-colab-cli', 'colab', '--auth', 'oauth2']
QUEUE_STATE = WORK / 'colab_queue_state.json'


def main():
    attempts = json.loads(QUEUE_STATE.read_text()) if QUEUE_STATE.exists() else {}
    while True:
        state = json.loads(STATE.read_text())
        if state.get('complete'):
            print('All three pilots completed; no more Colab workers needed.', flush=True)
            return
        registrations = [json.loads(p.read_text()) for p in WORK.glob('reward-penalty-*.json')]
        if any(r.get('provider') == 'colab' and r.get('phase') == 'starting' for r in registrations):
            time.sleep(30)
            continue
        available = []
        for arm in ARMS:
            if arm in state.get('completed', {}) or attempts.get(arm, 0) >= 3:
                continue
            prefixes = {j['checkpoint_prefix'] + arm + '/' for j in state['jobs'] if j['arm'] == arm}
            prefixes.update(r['checkpoint_prefix'] + arm + '/' for r in registrations
                            if r.get('provider') == 'colab' and r['arm'] == arm)
            if arm == ARMS[0]:
                prefixes.add(ORIGINAL_PREFIX + arm + '/')
            latest = []
            for prefix in sorted(prefixes):
                markers = objects(prefix + 'checkpoints/')
                steps = [int(x['Key'].split('/checkpoint-')[1].split('/')[0]) for x in markers
                         if x['Key'].endswith('/completed_queries.json')]
                if steps:
                    latest.append((max(steps), prefix))
            if latest:
                step, prefix = max(latest)
                if step < 25:
                    available.append((step, arm, prefix))
            elif state.get('selected', {}).get(arm) is None:
                available.append((0, arm, None))
        if not available:
            if all(arm in state.get('completed', {}) or attempts.get(arm, 0) >= 3 for arm in ARMS):
                print('Colab retry limit reached; saved AWS work continues independently.', flush=True)
                return
            time.sleep(30)
            continue
        _, arm, prefix = min(available)
        session = 'reward-penalty-a100-' + arm.split('-')[-1] + '-q' + str(attempts.get(arm, 0) + 1)
        created = subprocess.run(CLI + ['new', '--session', session, '--gpu', 'A100', '--high-mem'])
        if created.returncode:
            time.sleep(60)
            continue
        command = ['uv', 'run', '--with', 'boto3', '--with', 'google-colab-cli', 'python', '-u', 'scripts/run_colab_reward_penalty.py',
                   '--session', session, '--arm', arm]
        if prefix:
            command += ['--resume-prefix', prefix]
        log = (WORK / (session + '-controller.log')).open('a')
        try:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
        finally:
            log.close()
            subprocess.run(CLI + ['stop', '-s', session], check=False)
        attempts[arm] = attempts.get(arm, 0) + 1
        QUEUE_STATE.write_text(json.dumps(attempts, indent=2))
        print(f'Colab acceleration attempt for {arm} ended with code {result.returncode}', flush=True)


if __name__ == '__main__':
    main()
