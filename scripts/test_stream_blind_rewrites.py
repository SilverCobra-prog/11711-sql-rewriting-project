"""Exercise persistence and resume using synthetic SQL, never recorded as model results."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from blind_rewrite_pass import digest
from query_diagnostics import save
from stream_blind_rewrites import StreamingBenchmark


class StreamTests(unittest.TestCase):
    def fixture(self,root):
        source=root/'rewrite';source.mkdir();(source/'responses').mkdir()
        (source/'inputs.jsonl').write_text('test manifest')
        (source/'requests.jsonl').write_text('test requests')
        baseline=root/'baseline.csv';baseline.write_text('query_index,status,execution_ms\n1,ok,4\n2,ok,4\n')
        sql='SELECT 1 AS x\n'
        response={'status':'generated','model_id':'synthetic-test-only','candidate_sql':sql,
            'candidate_sha256':digest(sql),'input_sha256':digest('SELECT 1'),'generation_ms':10}
        save(source/'responses/key.json',response)
        rows=[dict(query_index=i,dataset='test',query_id=str(i),role='original',request_key='key',
            input_sha256=digest('SELECT 1'),input_sql='SELECT 1',task={'query_index':i}) for i in (1,2)]
        return source,baseline,response,rows

    def test_sql_is_exactly_saved_before_execution_and_csv_is_resumable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source,baseline,response,rows=self.fixture(root)
            output=root/'output.csv'
            runner=StreamingBenchmark(source,root/'work',baseline,output,rows,300,3600)
            def execute(directory,shared,task,stage,budget,heartbeat,execution_limit_ms=None):
                self.assertEqual(Path(task['executed_path']).read_text(),response['candidate_sql'])
                return {'status':'ok','execution_ms':2,'disk_read_bytes':0},root
            with patch('stream_blind_rewrites.run_attempt',side_effect=execute) as worker:
                runner.accept({'request_key':'key'},response)
                self.assertEqual(worker.call_count,2)
                resumed=StreamingBenchmark(source,root/'work',baseline,output,rows,300,3600)
                resumed.accept({'request_key':'key'},response)
                self.assertEqual(worker.call_count,2)
            with output.open(newline='') as file:records=list(csv.DictReader(file))
            self.assertEqual(len(records),2)
            self.assertEqual(records[0]['rewritten_sql'],response['candidate_sql'])
            self.assertEqual(records[0]['generation_ms'],'10')
            self.assertEqual(records[0]['rewritten_execution_ms'],'2')
            self.assertEqual(records[0]['equivalence_status'],'not_checked')

    def test_timeout_is_deferred_then_retry_replaces_csv_row(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source,baseline,response,rows=self.fixture(root)
            runner=StreamingBenchmark(source,root/'work',baseline,root/'out.csv',rows,300,3600)
            results=[({'status':'timeout'},root),({'status':'ok','execution_ms':1},root),
                     ({'status':'ok','execution_ms':2},root)]
            with patch('stream_blind_rewrites.run_attempt',side_effect=results) as worker:
                runner.accept({'request_key':'key'},response)
                self.assertEqual(runner.observed[1]['status'],'deferred')
                runner.retries()
                self.assertEqual([call.args[3] for call in worker.call_args_list],['first','first','retry'])
            with (root/'out.csv').open(newline='') as file:records=list(csv.DictReader(file))
            self.assertEqual(len(records),2)
            self.assertTrue(all(row['rewritten_status']=='ok' for row in records))
            self.assertEqual(len((root/'work/stream-attempts.jsonl').read_text().splitlines()),3)

    def test_changed_response_is_rejected_on_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source,baseline,response,rows=self.fixture(root)
            runner=StreamingBenchmark(source,root/'work',baseline,root/'out.csv',rows,300,3600)
            with patch('stream_blind_rewrites.run_attempt',return_value=({'status':'ok'},root)):
                runner.accept({'request_key':'key'},response)
            save(source/'responses/key.json',{**response,'candidate_sql':'SELECT 2'})
            with self.assertRaisesRegex(ValueError,'Response changed'):
                StreamingBenchmark(source,root/'work',baseline,root/'out.csv',rows,300,3600)

    def test_explicit_concurrency_upgrade_keeps_completed_attempts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source,baseline,response,rows=self.fixture(root)
            runner=StreamingBenchmark(source,root/'work',baseline,root/'out.csv',rows,300,3600)
            with patch('stream_blind_rewrites.run_attempt',return_value=({'status':'ok'},root)):
                runner.accept({'request_key':'key'},response)
            with self.assertRaisesRegex(ValueError,'configuration differs'):
                StreamingBenchmark(source,root/'work',baseline,root/'out.csv',rows,300,3600,4)
            resumed=StreamingBenchmark(source,root/'work',baseline,root/'out.csv',rows,300,3600,4,True)
            with patch('stream_blind_rewrites.run_attempt') as worker:
                resumed.accept({'request_key':'key'},response)
                worker.assert_not_called()
            self.assertEqual(len(resumed.observed),2)
            self.assertEqual(len(list((root/'work/history').glob('*.json'))),1)


if __name__=='__main__':unittest.main()
