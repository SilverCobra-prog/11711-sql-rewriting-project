"""Frozen, training/validation-only GRPO diagnostic experiment design."""
import hashlib
import json
import math
from pathlib import Path

VERSION = 'grpo-small-v1'
ARMS = [
    {'id': 'sql-current-3g-5s', 'input_mode': 'sql', 'reward_mode': 'current', 'generations': 3, 'steps': 5},
    {'id': 'explain-current-3g-5s', 'input_mode': 'explain', 'reward_mode': 'current', 'generations': 3, 'steps': 5},
    {'id': 'explain-speed-3g-10s', 'input_mode': 'explain', 'reward_mode': 'speed', 'generations': 3, 'steps': 10},
    {'id': 'explain-speed-8g-5s', 'input_mode': 'explain', 'reward_mode': 'speed', 'generations': 8, 'steps': 5},
]
EVALUATIONS = [
    {'id': 'base-sql', 'input_mode': 'sql', 'adapter': None},
    {'id': 'base-explain', 'input_mode': 'explain', 'adapter': None},
    {'id': 'sql-current-3g-5s', 'input_mode': 'sql', 'adapter': 'sql-current-3g-5s/adapter'},
    {'id': 'explain-current-3g-5s', 'input_mode': 'explain', 'adapter': 'explain-current-3g-5s/adapter'},
    {'id': 'explain-speed-3g-5s', 'input_mode': 'explain', 'adapter': 'explain-speed-3g-10s/step5-adapter'},
    {'id': 'explain-speed-3g-10s', 'input_mode': 'explain', 'adapter': 'explain-speed-3g-10s/adapter'},
    {'id': 'explain-speed-8g-5s', 'input_mode': 'explain', 'adapter': 'explain-speed-8g-5s/adapter'},
]


def sha(value):
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def save(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + '.part')
    part.write_text(json.dumps(value, indent=2) + '\n'); part.replace(path)


def speed_only_reward(speedup, band):
    if speedup <= 0 or not math.isfinite(speedup):
        raise ValueError('Speedup must be finite and positive')
    if abs(math.log(speedup)) <= math.log(1 + band):
        return 0.0
    return max(-1.0, min(1.0, math.log2(speedup)))


def microbatch(generations, batch_size=None):
    # Preserve four prompts per update while limiting activation memory on L4.
    batch = (3 if generations == 3 else 4) if batch_size is None else batch_size
    responses = 4 * generations
    if not isinstance(batch, int) or isinstance(batch, bool) or batch < 1 or responses % batch:
        raise ValueError('Microbatch does not divide rollout batch')
    return batch, responses // batch


def load_frozen(directory):
    directory = Path(directory)
    manifest = json.loads((directory / 'manifest.json').read_text())
    for name, digest in manifest['files'].items():
        if sha((directory / name).read_bytes()) != digest:
            raise ValueError('Frozen experiment input changed: ' + name)
    train = [json.loads(l) for l in (directory / 'train.jsonl').read_text().splitlines()]
    validation = [json.loads(l) for l in (directory / 'validation.jsonl').read_text().splitlines()]
    return manifest, train, validation


def install_measurement_audit(env, directory):
    """Retain raw DuckDB profiles and execution durations without altering rewards."""
    import threading
    import time
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    original_run=env._run;original_profile=env.profile_json
    lock=threading.Lock();counter=0
    def run(cur, sql, timeout):
        started=time.monotonic()
        try:
            rows,seconds=original_run(cur,sql,timeout)
        except Exception as error:
            record={'sql_sha256':sha(sql),'status':'error','error_type':type(error).__name__,'wall_seconds':time.monotonic()-started}
            with lock,(directory/'executions.jsonl').open('a') as stream:stream.write(json.dumps(record)+'\n')
            raise
        record={'sql_sha256':sha(sql),'status':'ok','execution_seconds':seconds,'rows':len(rows)}
        with lock,(directory/'executions.jsonl').open('a') as stream:stream.write(json.dumps(record)+'\n')
        return rows,seconds
    def profile(cur, sql, timeout):
        nonlocal counter
        result=original_profile(cur,sql,timeout)
        with lock:
            counter+=1
            save(directory/f'profile-{counter:06d}-{sha(sql)[:16]}.json',result)
        return result
    env._run=run;env.profile_json=profile
