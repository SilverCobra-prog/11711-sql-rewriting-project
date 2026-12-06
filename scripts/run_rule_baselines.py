"""Resumable frozen-v8 rule baseline generation and exact DuckDB measurement.

Uses public Java bytecode, never held-out rewrite references. Run generation
separately from measurement to avoid a JVM competing with timed DuckDB workers.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import selectors
import subprocess
import sys
import time

import duckdb
import manual_pass_harness as harness
from evaluate_ministral_sft import summarize

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'benchmarks/rule_baselines/v8'


def append(path, record):
    with path.open('a') as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + '\n')


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def schema(task):
    """Read catalog only; use zero-row ID fixture schemas rather than large loads.

    Native DB cardinalities are catalog estimates. ID cardinalities are unknown,
    explicitly set to 1000 for the cost-based baseline, never measured on zeros.
    """
    con = duckdb.connect(task['database'], read_only=task['database'] != ':memory:')
    notes = []
    try:
        if task['plan']:
            for block in task['plan'].get('loads', []):
                for statement in con.extract_statements(block):
                    sql = statement.query.strip().rstrip(';')
                    if re.match(r'(?:CALL\s+)?(?:dbgen|dsdgen)\s*\(', sql, re.I):
                        source = 'tpch' if 'dbgen' in sql.lower() else 'tpcds'
                        path = ROOT / f'benchmarks/{source}/data/{source}-sf0.01.duckdb'
                        source_con = duckdb.connect(str(path), read_only=True)
                        try:
                            for ddl, in source_con.execute('SELECT sql FROM duckdb_tables()').fetchall():
                                con.execute(ddl)
                        finally:
                            source_con.close()
                    elif re.match(r'CREATE\s+(?:TEMP(?:ORARY)?\s+)?(?:TABLE|VIEW)\b', sql, re.I):
                        match = re.match(r'(CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+\S+\s+)AS\s+([\s\S]+)', sql, re.I)
                        if match:
                            con.execute(match[1] + 'AS SELECT * FROM (' + match[2] + ') AS schema_only LIMIT 0')
                        else:
                            con.execute(sql)
                    else:
                        notes.append('Skipped data/settings statement: ' + sql[:100])
        tables = con.execute('SELECT table_name, estimated_size FROM duckdb_tables() WHERE NOT internal').fetchall()
        views = con.execute('SELECT view_name, NULL FROM duckdb_views() WHERE NOT internal').fetchall()
        ddl, learned = [], []
        for name, rows in tables + views:
            cols = con.execute('DESCRIBE SELECT * FROM ' + quoted(name)).fetchall()
            columns = [{'name': c[0], 'type': c[1]} for c in cols]
            # Keep original scalar types; unsupported types fail visibly in Calcite.
            definition = ', '.join('`' + c['name'].replace('`', '``') + '` ' + c['type'] for c in columns)
            ddl.append('CREATE TABLE `' + name.replace('`', '``') + '` (' + definition + ')')
            learned.append(dict(table=name, rows=int(rows) if rows is not None and not task['plan'] else 1000,
                                columns=columns))
        return dict(ddl=ddl, schema=learned, schema_notes=notes,
                    cardinality_source='unknown_default_1000' if task['plan'] else 'duckdb_catalog_estimated_size',
                    schema_policy='column_types_only_no_keys')
    finally:
        con.close()


class Worker:
    def __init__(self, args, directory):
        self.args, self.directory, self.process = args, directory, None

    def close(self):
        if self.process is not None:
            self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()
            self.log.close()
            self.process = None

    def request(self, req):
        if self.process is None:
            self.log = (self.directory / 'java.stderr.log').open('a')
            source_root = self.args.source_root or self.args.jar.parent
            cwd = (source_root / 'LearnedRewrite' if self.args.baseline == 'learned'
                   else source_root / 'LLM-R2/src' if self.args.baseline == 'llmr2' else ROOT)
            self.process = subprocess.Popen([sys.executable, str(ROOT / 'scripts/rule_baseline_worker.py'),
                                             '--jar', str(self.args.jar), '--engine', self.args.baseline],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=self.log, text=True, bufsize=1, cwd=cwd)
        start = time.monotonic()
        self.process.stdin.write(json.dumps(req) + '\n')
        self.process.stdin.flush()
        selector = selectors.DefaultSelector()
        selector.register(self.process.stdout, selectors.EVENT_READ)
        try:
            if not selector.select(self.args.generation_timeout):
                self.close()
                return dict(status='generation_timeout', generation_seconds=time.monotonic() - start)
            line = self.process.stdout.readline()
            if not line:
                self.close()
                return dict(status='generation_error', error='JVM exited without response')
            return json.loads(line)
        finally:
            selector.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', choices=['calcite', 'learned', 'llmr2'], required=True)
    parser.add_argument('--jar', type=Path, required=True)
    parser.add_argument('--source-root', type=Path, help='Parent of the pinned upstream checkouts; defaults to JAR parent')
    parser.add_argument('--phase', choices=['generate', 'evaluate'], required=True)
    parser.add_argument('--generation-timeout', type=int, default=60)
    parser.add_argument('--threshold', type=float, default=1.1)
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--threads', type=int, default=2)
    parser.add_argument('--equivalence-timeout', type=int, default=300)
    parser.add_argument('--timing-timeout', type=int, default=300)
    parser.add_argument('--setup-timeout', type=int, default=120)
    parser.add_argument('--memory-limit', default='12GB')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    args.allow_empty_results = False
    if args.baseline == 'llmr2' and args.phase == 'generate':
        parser.error('Use run_llmr2_bedrock.py for LLM-guided generation')
    split = ROOT / 'benchmarks/splits/v8'
    rows = [{**r, 'eval_set': name} for name in ('ood_test',)
            for r in harness.read_jsonl(split / (name + '.jsonl'))]
    if args.limit:
        rows = rows[:args.limit]
    tasks = {r['query_index']: r for r in harness.read_jsonl(split / 'execution_tasks.jsonl')}
    directory = OUT / args.baseline
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ('generation.jsonl' if args.phase == 'generate' else 'evaluation.jsonl')
    done = {r['query_index']: r for r in harness.read_jsonl(path)} if path.exists() else {}
    if args.phase == 'generate':
        receipt = dict(baseline=args.baseline, jar_sha256=hashlib.sha256(args.jar.read_bytes()).hexdigest(),
                       split_hashes={name: hashlib.sha256((split / (name + '.jsonl')).read_bytes()).hexdigest()
                                     for name in ('ood_test',)},
                       generation_timeout=args.generation_timeout, learned_mcts_budget=20,
                       settings=vars(args), started_utc=harness.utc_now())
        receipt['settings'] = {k: str(v) if isinstance(v, Path) else v for k, v in receipt['settings'].items()}
        receipt_path = directory / 'receipt.json'
        if not receipt_path.exists():
            receipt_path.write_text(json.dumps(receipt, indent=2) + '\n')
        worker = Worker(args, directory)
    else:
        generated = {r['query_index']: r for r in harness.read_jsonl(directory / 'generation.jsonl')}
        bench = harness.Bench(args)
    try:
        for n, row in enumerate(rows, 1):
            index = row['query_index']
            if index in done:
                if done[index]['input_sha256'] != row['input_sha256']:
                    raise ValueError('Stale result for query ' + str(index))
                continue
            _, task, sql = harness.load_job(row, tasks)
            record = {k: row[k] for k in ('query_index', 'dataset', 'query_id', 'eval_set', 'input_sha256')}
            if args.phase == 'generate':
                try:
                    catalog = schema(task)
                    record.update(worker.request(dict(sql=sql, **catalog)), **catalog)
                except Exception as error:
                    record.update(status='schema_error', error=str(error)[:4000])
            else:
                generation = generated[index]
                if generation['input_sha256'] != row['input_sha256']:
                    raise ValueError('Stale generation')
                if generation['status'] != 'generated':
                    record.update(status=generation['status'], error=generation.get('error'))
                else:
                    record.update(bench.measure(task, sql, generation['sql']), rewrite_sql=generation['sql'])
            append(path, record)
            done[index] = record
            print(f'{args.baseline} {args.phase} [{n}/{len(rows)}] {index}: {record["status"]}', flush=True)
    finally:
        if args.phase == 'generate':
            worker.close()
    if args.phase == 'evaluate':
        (directory / 'summary.json').write_text(json.dumps(summarize(list(done.values())), indent=2) + '\n')


if __name__ == '__main__':
    main()
