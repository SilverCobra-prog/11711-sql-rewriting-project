"""Test real profiling, OS counters, interruption and recovery of killed workers."""
import json
import multiprocessing as mp
import os
from pathlib import Path
import tempfile
import time
import unittest

import duckdb
from execute_all_queries import execute_phase
from query_diagnostics import Diagnostics, Telemetry, process_sample, recover_diagnostics


def long_worker(path):
    con=duckdb.connect();diag=Diagnostics(path,{'query_index':1});diag.configure(con)
    execute_phase(con,'SELECT sum(i::DOUBLE) FROM range(1000000000000) t(i)',None,diagnostics=diag)


class DiagnosticsTests(unittest.TestCase):
    def test_os_disk_and_cpu_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            before=process_sample()
            with open(Path(tmp)/'io.bin','wb') as output:
                output.write(os.urandom(2*1024*1024));output.flush();os.fsync(output.fileno())
            after=process_sample()
            self.assertIn('disk_io_source',after,after)
            self.assertGreaterEqual(after['disk_write_bytes'],before['disk_write_bytes'])
            sampler=Telemetry(Path(tmp)/'samples.jsonl')
            stop=time.monotonic()+.06
            while time.monotonic()<stop:sum(range(1000))
            metrics=sampler.finish()
            self.assertGreater(metrics['cpu_utilization_percent'],0)
            self.assertGreater(metrics['peak_rss_bytes'],0)

    def test_every_statement_has_its_own_complete_profile(self):
        with tempfile.TemporaryDirectory() as tmp, duckdb.connect() as con:
            diag=Diagnostics(tmp,{'query_index':1});diag.configure(con);diag.context(con,':memory:')
            result=execute_phase(con,'SELECT sum(i) FROM range(1000) t(i); SELECT 42 AS answer',5,diagnostics=diag)
            self.assertEqual(result['status'],'ok',result)
            metrics=diag.finish(con)
            self.assertEqual((metrics['profiles_available'],metrics['profiles_expected']),(2,2))
            self.assertGreater(metrics['execution_ms'],0)
            for file in Path(tmp).glob('*/profile.json'):
                profile=json.loads(file.read_text())
                for name in ('system_peak_buffer_memory','system_peak_temp_dir_size','cpu_time','latency','children'):
                    self.assertIn(name,profile)
                self.assertIn('planner_binding',profile)
            for file in Path(tmp).glob('*/statement.json'):
                statement=json.loads(file.read_text())
                self.assertEqual({r['explain_key'] for r in statement['plans']},{'logical_plan','logical_opt','physical_plan'})
                self.assertTrue(statement['result_schema'])
            self.assertTrue((Path(tmp)/'logs.json').exists())

    def test_interrupted_execution_retains_os_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp, duckdb.connect() as con:
            diag=Diagnostics(tmp,{'query_index':1});diag.configure(con)
            result=execute_phase(con,'SELECT sum(i::DOUBLE) FROM range(1000000000000) t(i)',.1,diagnostics=diag)
            self.assertEqual(result['status'],'timeout',result)
            metrics=diag.finish(con)
            self.assertGreater(metrics['execution_ms'],0)
            self.assertGreater(metrics['cpu_user_seconds']+metrics['cpu_system_seconds'],0)

    def test_parent_recovers_metrics_after_terminating_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            process=mp.get_context('spawn').Process(target=long_worker,args=(tmp,));process.start()
            try:
                deadline=time.monotonic()+10
                samples=[]
                while time.monotonic()<deadline:
                    samples=list(Path(tmp).glob('*/resources.jsonl'))
                    if samples and len(samples[0].read_text().splitlines())>=2:break
                    time.sleep(.05)
                self.assertTrue(samples)
            finally:
                process.terminate();process.join(2)
                if process.is_alive():process.kill();process.join()
            metrics=recover_diagnostics(tmp)
            self.assertTrue(metrics['metrics_partial'])
            self.assertGreater(metrics['execution_ms'],0)
            self.assertGreater(metrics['peak_rss_bytes'],0)


if __name__=='__main__':unittest.main()
