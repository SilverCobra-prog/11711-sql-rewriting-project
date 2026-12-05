# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Shared measurement harness for manual SQL rewrite passes (no LLM API calls).

A candidate rewrite of a v5 silver query qualifies when it is exactly result-
equivalent to the original on the benchmark fixture and its paired speedup is
above the threshold (1.1x) in two independent timing rounds. All DuckDB work
reuses the repository runner (execute_all_queries.child) and comparator
(result_equivalence.compare_results) in isolated worker processes.

Used by record_manual_rewrite.py, manual_pass_worker.py, manual_pass_queue.py
and merge_manual_promotions.py. See benchmarks/MANUAL_PASSES.md.
"""
from datetime import datetime, timezone
import hashlib
import json
import multiprocessing as mp
from pathlib import Path
import queue
import re
import statistics
import sys
import tempfile
import threading
import time
import types

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

# query_diagnostics imports the Unix-only ``resource`` module at import time. It is
# only used when profiling, which this script never enables, so a stub is safe.
try:
    import resource  # noqa: F401
except ImportError:
    stub = types.ModuleType('resource')
    def _unavailable(*_args, **_kwargs):
        raise OSError('resource is unavailable on this platform')
    stub.getrusage = _unavailable
    stub.RUSAGE_SELF = 0
    stub.RUSAGE_CHILDREN = -1
    sys.modules['resource'] = stub

import duckdb  # noqa: E402

import execute_all_queries as runner  # noqa: E402
from benchmark_duckdb import BASE  # noqa: E402


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def normalized(sql):
    return re.sub(r'\s+', ' ', sql).strip().rstrip(';').strip().lower()


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def write_jsonl(path, rows):
    path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')


# ---------------------------------------------------------------------------
# DuckDB workers (spawned processes; must stay top-level for pickling)
# ---------------------------------------------------------------------------

def _timed(con, statements):
    elapsed = 0.0
    counts = []
    for statement in statements:
        count = 0
        start = time.perf_counter()
        con.execute(statement)
        while batch := con.fetchmany(10000):
            count += len(batch)
        elapsed += time.perf_counter() - start
        counts.append(count)
    return elapsed * 1000, counts


def _measure(con, original, candidate, repeats):
    left = con.extract_statements(original)
    right = con.extract_statements(candidate)
    if not left or len(left) != len(right) or any(str(s.type) != 'StatementType.SELECT' for s in left + right):
        raise ValueError('Paired timing requires matching read-only SELECT statement counts')
    _, expected_left = _timed(con, left)    # warm-up
    _, expected_right = _timed(con, right)  # warm-up
    samples = {'original': [], 'rewrite': []}
    for i in range(repeats):
        order = [('original', left, expected_left), ('rewrite', right, expected_right)]
        if i % 2:
            order.reverse()
        for label, statements, counts in order:
            milliseconds, observed = _timed(con, statements)
            if observed != counts:
                raise ValueError('Result cardinality changed across repeated executions')
            samples[label].append(milliseconds)
    baseline = statistics.median(samples['original'])
    rewrite = statistics.median(samples['rewrite'])
    return {'status': 'ok', 'paired_original_ms': baseline, 'paired_rewrite_ms': rewrite,
            'paired_speedup': baseline / rewrite if rewrite > 0 else float('inf'),
            'samples_ms': samples, 'repeats': repeats}


def equivalence_worker(channel, task, settings):
    runner.child(channel, task, settings)


def timing_worker(channel, task, settings, original_sql, repeats):
    """Run the runner's normal fixture setup, then time original vs rewrite."""
    state = {}
    original_localized = runner.localized
    previous_phase = runner.execute_phase

    def localized(sql, workspace, notes):
        state['workspace'] = workspace
        return original_localized(sql, workspace, notes)

    def phase(con, sql, timeout, **kwargs):
        if kwargs.get('phase_name', 'query') != 'query':
            return previous_phase(con, sql, timeout, **kwargs)
        original = original_sql
        if task['plan'] is not None:
            original = original_localized(original, state['workspace'], set())
        timer = threading.Timer(timeout, con.interrupt) if timeout else None
        if timer:
            timer.daemon = True
            timer.start()
        try:
            return _measure(con, original, sql, repeats)
        except Exception as error:
            return {'status': 'error', 'error': str(error)}
        finally:
            if timer:
                timer.cancel()
                timer.join()

    runner.localized = localized
    runner.execute_phase = phase
    runner.child(channel, task, settings)


def run_isolated(target, args, timeout):
    context = mp.get_context('spawn')
    channel = context.Queue()
    process = context.Process(target=target, args=(channel, *args))
    process.start()
    try:
        return channel.get(timeout=timeout)
    except queue.Empty:
        return {'status': 'timeout', 'error': f'Worker produced no result within {timeout}s'}
    finally:
        process.join(2)
        if process.is_alive():
            process.terminate()
            process.join(5)
        if process.is_alive():
            process.kill()
            process.join()
        channel.close()


# ---------------------------------------------------------------------------
# Measurement of one candidate
# ---------------------------------------------------------------------------

class Bench:
    def __init__(self, args):
        self.args = args
        self.lock = threading.Lock()

    def settings(self, scratch, timeout):
        # A memory cap keeps one runaway query from exhausting the machine; DuckDB spills
        # or fails that query instead. It applies equally to original and rewrite.
        memory = getattr(self.args, 'memory_limit', None) or '1000000TB'
        return dict(threads=self.args.threads, memory=memory, spill='-1', profile=False,
                    scratch=scratch, timeout=timeout, setup_timeout=self.args.setup_timeout,
                    case_timeout=timeout + self.args.setup_timeout)

    def _equivalence(self, task, original_sql, candidate_sql):
        with tempfile.TemporaryDirectory(prefix='claude-eq-') as temporary:
            scratch = Path(temporary) / 'scratch'
            scratch.mkdir()
            job = {**task, 'sql': candidate_sql, 'validation_original_sql': original_sql}
            settings = self.settings(scratch, self.args.equivalence_timeout)
            return run_isolated(equivalence_worker, (job, settings),
                                settings['case_timeout'] + 30)

    def _timing(self, task, original_sql, candidate_sql):
        with tempfile.TemporaryDirectory(prefix='claude-time-') as temporary:
            scratch = Path(temporary) / 'scratch'
            scratch.mkdir()
            job = {**task, 'sql': candidate_sql}
            settings = self.settings(scratch, self.args.timing_timeout)
            result = run_isolated(timing_worker, (job, settings, original_sql, self.args.repeats),
                                  settings['case_timeout'] + 30)
        keep = ('status', 'error', 'paired_original_ms', 'paired_rewrite_ms', 'paired_speedup',
                'samples_ms', 'repeats', 'setup_notes')
        return {k: result[k] for k in keep if k in result}

    def measure(self, task, original_sql, candidate_sql):
        threshold = self.args.threshold
        record = {'candidate_sha256': sha256(candidate_sql), 'threshold': threshold}
        if normalized(candidate_sql) == normalized(original_sql):
            return {**record, 'status': 'unchanged'}
        with self.lock:
            equivalence = self._equivalence(task, original_sql, candidate_sql)
            record['equivalence'] = {k: equivalence.get(k) for k in
                                     ('status', 'equivalence_status', 'equivalence_reason', 'error')}
            if equivalence.get('status') != 'ok' or equivalence.get('equivalence_status') != 'equivalent':
                if equivalence.get('equivalence_status') == 'different':
                    status = 'not_equivalent'
                elif equivalence.get('status') in ('timeout', 'regression_limit'):
                    status = 'equivalence_timeout'
                else:
                    status = 'not_verified'
                return {**record, 'status': status}
            statements = equivalence.get('comparison_statements') or []
            record['original_rows'] = [s.get('original_rows') for s in statements]
            if not self.args.allow_empty_results and all(s.get('original_rows') == 0 for s in statements):
                # Empty output matches almost anything (e.g. an added LIMIT 0), so
                # equivalence on this fixture says nothing. Do not promote.
                return {**record, 'status': 'empty_result_unverifiable'}
            first = self._timing(task, original_sql, candidate_sql)
            record.update({k: v for k, v in first.items() if k != 'status'})
            if first.get('status') != 'ok':
                return {**record, 'status': 'timing_error'}
            if not first['paired_speedup'] > threshold:
                return {**record, 'status': 'below_threshold'}
            confirmation = self._timing(task, original_sql, candidate_sql)
            record['confirmation'] = confirmation
            if confirmation.get('status') != 'ok':
                return {**record, 'status': 'confirmation_error'}
            if not confirmation['paired_speedup'] > threshold:
                return {**record, 'status': 'not_confirmed'}
            return {**record, 'status': 'qualified'}


def qualified(measurement):
    return bool(measurement) and measurement.get('status') == 'qualified'


# ---------------------------------------------------------------------------
# Journal and precheck
# ---------------------------------------------------------------------------

class Journal:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.histories = {}
        if path.exists():
            for record in read_jsonl(path):
                self.histories.setdefault(record['query_index'], []).append(record)
        for history in self.histories.values():
            history.sort(key=lambda r: r['pass_number'])

    def append(self, record):
        with self.lock:
            self.histories.setdefault(record['query_index'], []).append(record)
            with self.path.open('a', encoding='utf-8', newline='\n') as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + '\n')


def done(history, passes):
    statuses = [(a.get('measurement') or {}).get('status') for a in history]
    # An empty original result makes every later pass unverifiable too.
    return ('qualified' in statuses or 'empty_result_unverifiable' in statuses
            or len(history) >= passes)


class Precheck:
    """Cached check that the original matches itself under the equivalence harness.

    A query whose own output differs between runs (e.g. ORDER BY with ties plus
    LIMIT) can never pass, so it is skipped before any Claude call.
    """
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.results = {r['query_index']: r for r in read_jsonl(path)} if path.exists() else {}

    def check(self, row, task, original_sql, bench):
        index = row['query_index']
        cached = self.results.get(index)
        if cached and cached['input_sha256'] == sha256(original_sql):
            return cached
        with bench.lock:
            result = bench._equivalence(task, original_sql, original_sql)
        statements = result.get('comparison_statements') or []
        if result.get('status') == 'ok' and result.get('equivalence_status') == 'equivalent':
            verdict = 'ok'
            if all(s.get('original_rows') == 0 for s in statements) and not bench.args.allow_empty_results:
                verdict = 'empty_result'
        elif result.get('equivalence_status') == 'different':
            verdict = 'nondeterministic'
        else:
            verdict = 'not_verifiable'
        record = {'query_index': index, 'input_sha256': sha256(original_sql), 'verdict': verdict,
                  'detail': result.get('equivalence_reason') or result.get('error') or result.get('status'),
                  'checked_utc': utc_now()}
        with self.lock:
            self.results[index] = record
            with self.path.open('a', encoding='utf-8', newline='\n') as stream:
                stream.write(json.dumps(record) + '\n')
        return record


def load_job(row, tasks):
    """Return (row, task, original_sql) ready for the runner."""
    task = dict(tasks[row['query_index']])
    if task['database'] != ':memory:':
        task['database'] = str((BASE / task['database']).resolve())
    # Split SQL already carries the DuckDB compatibility edits (its input_sha256
    # is the edited form). Clear executed_path so the runner does not re-apply
    # checksum-guarded edits to the original or to the rewrite.
    original_sql = row['sql']
    if sha256(original_sql) != row.get('input_sha256', sha256(original_sql)):
        raise ValueError(f'query {row["query_index"]}: sql does not match input_sha256')
    task['executed_path'] = ''
    return row, task, original_sql
