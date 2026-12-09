"""Freeze a stratified 100-query v8 pilot and profile originals before GPU launch."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys

from grpo_golden import load_tasks
from grpo_common import checksum

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / 'benchmarks/experiments/reward-penalty-pilot-20261208'
WORK = ROOT / 'benchmarks/results/reward-penalty-pilot-20261208'
SPLIT = ROOT / 'benchmarks/splits/v8'
CHANNELS = {'job.duckdb': ('jobdb', 'job/data/job.duckdb'),
            'stackoverflow-dba.duckdb': ('stackdb', 'sqlstorm/data/stackoverflow/stackoverflow-dba.duckdb'),
            'tpch-sf0.01.duckdb': ('tpchdb', 'tpch/data/tpch-sf0.01.duckdb'),
            'tpcds-sf0.01.duckdb': ('tpcdsdb', 'tpcds/data/tpcds-sf0.01.duckdb')}


def selected_tasks():
    rows = load_tasks(SPLIT)
    randomizer = random.Random(0)
    selected = []
    for dataset, count in [('duckdb', 5), ('sqlstorm', 95)]:
        selected.extend(randomizer.sample([r for r in rows if r['dataset'] == dataset], count))
    return sorted(selected, key=lambda r: r['query_index'])


def profile_one(request_path):
    import duckdb
    from grpo_explain import analyze, bounded
    request = json.loads(Path(request_path).read_text())
    con = duckdb.connect(request['database'], read_only=True, config={'threads': 2, 'memory_limit': '12GB'})
    try:
        text = bounded(analyze(con, request['sql'], timeout=60))
    finally:
        con.close()
    Path(request['output']).write_text(text)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--prepared-source', type=Path, default=Path('/private/tmp/grpo-original-prepared.jsonl'))
    p.add_argument('--profile-one', type=Path)
    args = p.parse_args()
    if args.profile_one:
        return profile_one(args.profile_one)
    tasks = selected_tasks()
    prior = {r['query_index']: r for r in map(json.loads, args.prepared_source.read_text().splitlines())}
    EXPERIMENT.mkdir(parents=True, exist_ok=True)
    out = WORK / 'input/golden'
    profiles = WORK / 'original-profiles'
    profiles.mkdir(parents=True, exist_ok=True)
    prepared, fixture_files = [], []
    for number, task in enumerate(tasks, 1):
        index = task['query_index']
        previous = prior[index]
        if previous['input_sha256'] != task['input_sha256']:
            raise ValueError(f'Stale prepared original {index}')
        original_db = previous['database']
        if '/fixtures/' in original_db:
            relative = Path(original_db).relative_to('/golden')
            local_db = out / relative
            remote_db = '/golden/' + str(relative)
            if not local_db.exists():
                raise FileNotFoundError(local_db)
            fixture_files.append(dict(path=str(relative), bytes=local_db.stat().st_size, sha256=checksum(local_db)))
        else:
            channel, relative = CHANNELS[Path(original_db).name]
            local_db = ROOT / 'benchmarks' / relative
            remote_db = f'/opt/ml/input/data/{channel}/{local_db.name}'
        analysis_path = profiles / f'{index}.txt'
        if not analysis_path.exists():
            if previous.get('explain_analyze', '').strip():
                analysis_path.write_text(previous['explain_analyze'])
            else:
                request = profiles / f'{index}.request.json'
                request.write_text(json.dumps(dict(sql=task['sql'], database=str(local_db), output=str(analysis_path))))
                subprocess.run([sys.executable, __file__, '--profile-one', str(request)], check=True, timeout=75)
        if not analysis_path.read_text().strip():
            raise ValueError(f'Empty original profiling context {index}')
        prepared.append({**task, 'database': remote_db, 'explain_analyze': analysis_path.read_text(),
                         'verification_scope': 'exact results on the frozen original benchmark fixture'})
        (WORK / 'preparation_status.json').write_text(json.dumps(dict(completed=number, total=100, query_index=index)))
        print(f'PILOT_PREP {number}/100 query={index} ready', flush=True)
    (out / 'golden_tasks.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in prepared))
    (out / 'preparation.json').write_text(json.dumps(dict(queries=100,
        golden_sha256=checksum(SPLIT / 'golden.jsonl'), tasks_sha256=checksum(out / 'golden_tasks.jsonl')), indent=2) + '\n')
    ids = [r['query_index'] for r in prepared]
    (EXPERIMENT / 'train.indices.json').write_text(json.dumps(ids, indent=2) + '\n')
    (EXPERIMENT / 'train.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in tasks))
    config = dict(experiment='reward-penalty-pilot-20261208', training_split='v8', seed=0,
        training_queries=100, optimizer_steps_per_arm=25, trajectories_per_query=4,
        queries_per_update=4, arms=[{'name': 'same-plan-' + str(p).replace('.', 'p'),
                                   'penalty_magnitude': p, 'same_ast_reward': -p, 'same_plan_reward': -p}
                                  for p in (0.5, 1.0, 2.0)],
        invalid_and_timeout_reward=-2.0, starting_policy='same pinned Ministral BF16 base, fresh rank-16 LoRA for each arm',
        base_model='mistralai/Ministral-3-14B-Instruct-2512-BF16',
        base_revision='e4cc03482199411cf0051723b3303e2c6a93c8b6',
        training_query_ids=ids, source_counts=dict(Counter(r['dataset'] for r in tasks)),
        training_manifest_sha256=checksum(EXPERIMENT / 'train.jsonl'),
        prepared_tasks_sha256=checksum(out / 'golden_tasks.jsonl'),
        fixtures=fixture_files, same_plan_gate='verified equivalent result, then same AST OR same DuckDB physical plan',
        original_query_context='fixed original EXPLAIN ANALYZE, cached before GPU allocation',
        evaluation_scope='pilot training diagnostics; no OOD/ID test queries used for training or reward tuning')
    (EXPERIMENT / 'config.json').write_text(json.dumps(config, indent=2) + '\n')
    print('Prepared and verified all 100 pilot inputs.', flush=True)


if __name__ == '__main__':
    main()
