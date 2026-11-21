"""Verify failure-only selection, isolated retry records, and complete result merging."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

from benchmark_duckdb import checksum
from blind_rewrite_pass import request_for,read_jsonl
from query_diagnostics import save
from retry_failed_rewrites import prepare_retry,merge_results


class RetryTests(unittest.TestCase):
    def test_prepare_selects_only_failures_and_preserves_parent(self):
        with tempfile.TemporaryDirectory() as temp:
            parent=Path(temp)/'parent';parent.mkdir();(parent/'responses').mkdir()
            rows=[{'query_index':i,'request_key':key,'input_sha256':'source'} for i,key in [(1,'ok'),(2,'bad'),(3,'bad')]]
            requests=[{'request_key':key,'input_sha256':'source','input_sql':'SELECT 1',
                       'request':request_for('SELECT 1',8192)} for key in ('ok','bad')]
            for name,values in [('inputs.jsonl',rows),('requests.jsonl',requests)]:
                (parent/name).write_text(''.join(json.dumps(row)+'\n' for row in values))
            save(parent/'prepare.json',{name+'_sha256':checksum(parent/name) for name in ('inputs.jsonl','requests.jsonl')})
            for key,status in [('ok','generated'),('bad','invalid_generation')]:
                save(parent/'responses'/(key+'.json'),{'status':status,'input_sha256':'source'})
            old=checksum(parent/'responses/bad.json');retry=Path(temp)/'retry'
            prepare_retry(parent,retry)
            selected=read_jsonl(retry/'inputs.jsonl');new_requests=read_jsonl(retry/'requests.jsonl')
            self.assertEqual([r['query_index'] for r in selected],[2,3])
            self.assertEqual(len(new_requests),1)
            self.assertEqual(new_requests[0]['request']['messages'],requests[1]['request']['messages'])
            self.assertEqual(new_requests[0]['request']['inferenceConfig'],{'temperature':0.2,'maxTokens':8192})
            self.assertEqual(checksum(parent/'responses/bad.json'),old)
            self.assertEqual(selected[0]['initial_request_key'],'bad')

    def test_merge_keeps_all_indices_and_initial_error_provenance(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);fields=['query_index','request_key','generation_status','rewritten_status','error']
            initial=[dict(zip(fields,values)) for values in [('1','a','generated','ok',''),('2','b','invalid_generation','generation_error','parse failed')]]
            retried=[dict(zip(fields,('2','c','generated','ok',''))) ]
            for path,rows in [(root/'initial.csv',initial),(root/'retry.csv',retried)]:
                with path.open('w',newline='') as target:
                    writer=csv.DictWriter(target,fieldnames=fields);writer.writeheader();writer.writerows(rows)
            merge_results(root/'initial.csv',root/'retry.csv',root/'combined.csv')
            with (root/'combined.csv').open(newline='') as source:merged=list(csv.DictReader(source))
            self.assertEqual([r['query_index'] for r in merged],['1','2'])
            self.assertEqual(merged[0]['rewrite_attempt'],'1')
            self.assertEqual(merged[1]['rewrite_attempt'],'2')
            self.assertEqual(merged[1]['initial_error'],'parse failed')
            self.assertEqual(merged[1]['request_key'],'c')
            self.assertEqual(merged[1]['initial_request_key'],'b')


if __name__=='__main__':unittest.main()
