"""Regression checks for default resource settings and optional deadlines.

Run: uv run --with duckdb==1.4.3 python -m unittest discover -s scripts -p test_benchmark_resources.py
"""
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import patch

import duckdb
from benchmark_duckdb import UNLIMITED_MEMORY, resource_config, worker
from execute_all_queries import execute_phase, child


class ResourceTests(unittest.TestCase):
    def settings(self):
        return dict(threads=None,memory=UNLIMITED_MEMORY,spill='-1',timeout=None,
                    setup_timeout=None,warmup=0,repeats=1)

    def test_effective_engine_settings(self):
        with duckdb.connect(config=resource_config(self.settings())) as con:
            settings=dict(con.execute("SELECT name, value FROM duckdb_settings() WHERE name IN ('memory_limit','max_temp_directory_size','threads')").fetchall())
            self.assertEqual(settings['memory_limit'],'888.1 PiB')
            self.assertEqual(settings['max_temp_directory_size'],'16383.9 PiB')
            self.assertGreater(int(settings['threads']),0)

    def test_optional_deadline_interrupts(self):
        with duckdb.connect() as con:
            result=execute_phase(con,'SELECT sum(i::DOUBLE) FROM range(1000000000000) t(i)',.05)
            self.assertEqual(result['status'],'timeout')

    def test_no_deadline_creates_no_timer(self):
        with duckdb.connect() as con, patch('threading.Timer',side_effect=AssertionError('Unexpected deadline')):
            result=execute_phase(con,'SELECT 42',None)
            self.assertEqual(result['status'],'ok')
            self.assertEqual(result['rows_returned'],1)

    def test_fixture_and_native_workers_without_deadlines(self):
        with tempfile.TemporaryDirectory() as directory:
            settings={**self.settings(),'scratch':Path(directory)}
            output=queue.Queue()
            task=dict(query_index=1,sql='SELECT * FROM fixture',database=':memory:',
                      plan=dict(requires=[],loads=["SET memory_limit='1MB'; SET threads=1; CREATE TABLE source AS SELECT 42 AS value; COPY source TO '${BENCHMARK_DIR}/rows.parquet' (FORMAT PARQUET); CREATE VIEW fixture AS SELECT * FROM '${BENCHMARK_DIR}/rows.parquet'"]))
            with patch('threading.Timer',side_effect=AssertionError('Unexpected deadline')):
                child(output,task,settings)
                result=output.get_nowait()
                self.assertEqual(result['status'],'ok',result)
                self.assertEqual(result['rows_returned'],1)
                self.assertIn('Fixture resource overrides skipped',result['setup_notes'])
                database=str(Path(directory)/'test.duckdb')
                duckdb.connect(database).close()
                worker(output,database,'SELECT 42',settings)
                self.assertEqual(output.get_nowait()['status'],'ok')


if __name__=='__main__':unittest.main()
