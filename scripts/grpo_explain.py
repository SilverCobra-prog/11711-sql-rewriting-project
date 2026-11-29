"""Original-query EXPLAIN ANALYZE input for the separate GRPO explain experiment.

Collection runs on the baseline Mac, before any model generation; it reuses the
benchmark worker's database/fixture setup. No candidate is executed or inspected.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import threading

POLICY = 'original-duckdb-explain-analyze-v1'
MAX_PLAN_CHARS = 10000


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def prompt(sql, analysis):
    if not analysis or not analysis.strip():
        raise ValueError('Original EXPLAIN ANALYZE output is required')
    instruction = ('Optimize the following SQL for DuckDB execution efficiency.\n'
        'Preserve its complete results: duplicate rows, NULL behavior, output columns and\n'
        'types, multiple result sets, and ordering where specified. Do not assume any\n'
        'schema constraints, indexes, row counts, statistics, or data distribution beyond\n'
        'the SQL and the original-query EXPLAIN ANALYZE below. Do not change file paths\n'
        'or add limits or filters that alter the results. Return only the complete\n'
        'rewritten SQL, without Markdown or explanation. Use only read-only SELECT/WITH\n'
        'or EXPLAIN statements. You have no tools, examples, or candidate execution feedback.\n'
        'The analysis describes one execution on the profiling database; preserve semantics\n'
        'on other data too.\n')
    return instruction + '\n<sql>\n' + sql + '\n</sql>\n<original_explain_analyze>\n' + analysis + '\n</original_explain_analyze>'


def bounded(text):
    if len(text) <= MAX_PLAN_CHARS:
        return text
    return text[:MAX_PLAN_CHARS] + '\n[EXPLAIN ANALYZE output truncated; SQL is complete]'


def analyze(con, sql, timeout=10):
    """Real DuckDB text output, including operator timings and actual cardinalities."""
    statements = con.extract_statements(sql)
    if not statements:
        raise ValueError('No statements to explain')
    outputs = []
    timer = threading.Timer(timeout, con.interrupt) if timeout is not None else None
    if timer:
        timer.daemon = True; timer.start()
    try:
        for i, statement in enumerate(statements, 1):
            if str(statement.type) not in ('StatementType.SELECT', 'StatementType.EXPLAIN'):
                raise ValueError('Only read-only query statements can be explained')
            query = statement.query
            if str(statement.type) == 'StatementType.EXPLAIN':
                query = re.sub(r'(?is)^(\s*(?:--[^\n]*\n|/\*.*?\*/\s*)*)EXPLAIN\s+(?:ANALYZE\s+)?', r'\1', query, count=1)
            rows = con.execute('EXPLAIN ANALYZE ' + query).fetchall()
            outputs.append(f'Statement {i}:\n' + '\n'.join(str(r[-1]) for r in rows))
    finally:
        if timer:
            timer.cancel(); timer.join()
    return '\n\n'.join(outputs)


def training_inputs(pool, sets, env, path):
    """Freeze once on dev DBs, before rollouts, isolated from reward timings."""
    expected = [(str(t['query_index']), sha(t['sql'])) for t in pool]
    if path.exists():
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        if [(r['task_id'], r['input_sha256']) for r in rows] != expected:
            raise ValueError('Saved EXPLAIN ANALYZE inputs differ from training pool')
        if any(r['policy'] != POLICY or sha(r['analysis']) != r['analysis_sha256'] for r in rows):
            raise ValueError('Saved EXPLAIN ANALYZE inputs changed')
    else:
        rows = []
        for t in pool:
            cur = env._db(sets[t['schema']]['dev']).cursor()
            try:
                text = analyze(cur, t['sql'], env.CFG.orig_timeout_s)
            finally:
                cur.close()
            rows.append({'task_id': str(t['query_index']), 'input_sha256': sha(t['sql']),
                         'policy': POLICY, 'analysis': text, 'analysis_sha256': sha(text)})
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    return {r['task_id']: bounded(r['analysis']) for r in rows}


def explain_worker(channel, task, settings):
    # The existing worker owns read-only connections, fixture localization and setup.
    import execute_all_queries as runner
    original = runner.execute_phase
    def phase(con, sql, timeout, **kwargs):
        if kwargs.get('phase_name', 'query') != 'query':
            return original(con, sql, timeout, **kwargs)
        try:
            return {'status': 'ok', 'explain_analyze': analyze(con, sql, timeout)}
        except Exception as error:
            return {'status': 'error', 'error': f'{type(error).__name__}: {error}'}
    runner.execute_phase = phase
    runner.child(channel, task, settings)


def load_test_inputs(path, tests):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    expected = [(int(t['query_index']), t['input_sha256']) for t in tests]
    if [(r['query_index'], r['input_sha256']) for r in rows] != expected:
        raise ValueError('Test EXPLAIN ANALYZE context does not cover frozen test manifest in order')
    if any(r['policy'] != POLICY or sha(r['analysis']) != r['analysis_sha256'] for r in rows):
        raise ValueError('Test EXPLAIN ANALYZE context changed')
    # Exact duplicate SQL shares the first original's analysis and one generation.
    by_hash = {}
    for row in rows:
        by_hash.setdefault(row['input_sha256'], bounded(row['analysis']))
    return by_hash


def collect(output, limit=None, timeout=300):
    import multiprocessing as mp
    import queue
    import tempfile
    from grpo_common import BASE, ROOT, read_jsonl
    from benchmark_duckdb import UNLIMITED_MEMORY
    tests = read_jsonl(BASE / 'splits/v1/test.jsonl')
    tasks = {r['query_index']: r for r in read_jsonl(BASE / 'splits/v1/execution_tasks.jsonl')}
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(line) for line in output.read_text().splitlines()] if output.exists() else []
    for old, test in zip(rows, tests):
        if old['query_index'] != test['query_index'] or old['input_sha256'] != test['input_sha256'] or old['policy'] != POLICY or sha(old['analysis']) != old['analysis_sha256']:
            raise ValueError('Existing collection differs from frozen inputs')
    if len(rows) > len(tests):
        raise ValueError('Too many collected contexts')
    prior = {r['input_sha256']: r for r in rows}
    context = mp.get_context('spawn')
    for test in tests[len(rows):len(rows) + limit if limit else None]:
        if test['input_sha256'] in prior:
            old = prior[test['input_sha256']]
            result = {k: old[k] for k in ('status', 'analysis', 'duckdb_version')}
        else:
            task = dict(tasks[test['query_index']])
            if task['database'] != ':memory:':
                task['database'] = str(BASE / task['database'])
            task.update(sql=test['sql'], source_sql=(BASE / test['source_path']).read_text(),
                        executed_path=str(output.parent / 'original-inputs' / f'{test["query_index"]:06d}.sql'))
            with tempfile.TemporaryDirectory(prefix='grpo-explain-') as temporary:
                scratch = Path(temporary) / 'scratch'; scratch.mkdir()
                settings = dict(threads=2, memory=UNLIMITED_MEMORY, spill='-1', profile=False,
                    scratch=scratch, timeout=timeout, setup_timeout=timeout, case_timeout=timeout)
                q = context.Queue()
                process = context.Process(target=explain_worker, args=(q, task, settings))
                process.start()
                try:
                    raw = q.get(timeout=timeout + 15)
                except queue.Empty:
                    raw = {'status': 'timeout', 'error': 'EXPLAIN ANALYZE collection deadline exceeded'}
                finally:
                    if process.is_alive():
                        process.join(2)
                    if process.is_alive():
                        process.terminate(); process.join(5)
                    if process.is_alive():
                        process.kill(); process.join()
                    q.close()
                ok = raw.get('status') == 'ok' and bool(raw.get('explain_analyze'))
                result = {'status': 'ok' if ok else raw.get('status', 'error'),
                    'analysis': raw['explain_analyze'] if ok else 'EXPLAIN ANALYZE unavailable: ' + raw.get('error', 'collection failed')[:300],
                    'duckdb_version': raw.get('duckdb_version')}
        row = {'query_index': test['query_index'], 'input_sha256': test['input_sha256'],
               'policy': POLICY, **result, 'analysis_sha256': sha(result['analysis'])}
        with output.open('a') as stream:
            stream.write(json.dumps(row) + '\n')
        rows.append(row); prior.setdefault(row['input_sha256'], row)
        print(f'{len(rows)}/{len(tests)} query {row["query_index"]}: {row["status"]}', flush=True)
    return len(rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--timeout', type=float, default=300)
    args = parser.parse_args()
    if args.timeout <= 0 or (args.limit is not None and args.limit < 1):
        parser.error('Timeout and optional limit must be positive')
    collect(args.output.resolve(), args.limit, args.timeout)


def fit_training_prompt(sql, analysis, tokenizer, completion_tokens, context_limit=4096):
    """Fit original-only analysis to the existing rollout budget; never trim SQL."""
    marker = '\n[EXPLAIN ANALYZE output truncated to fit the existing context budget]'
    def encoded(text):
        messages = [{'role': 'user', 'content': prompt(sql, text)}]
        ids = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                            enable_thinking=False, return_dict=False)
        return messages, len(ids)
    messages, length = encoded(analysis)
    if length + completion_tokens <= context_limit:
        return messages
    low, high = 0, len(analysis)
    best, length = encoded(marker)
    if length + completion_tokens > context_limit:
        raise ValueError('Original SQL alone exceeds the rollout context budget')
    while low <= high:
        middle = (low + high) // 2
        messages, length = encoded(analysis[:middle] + marker)
        if length + completion_tokens <= context_limit:
            best = messages; low = middle + 1
        else:
            high = middle - 1
    return best
