"""Verify prompt isolation and safe, single-response extraction without any API calls."""
import unittest
import threading
import duckdb
from blind_rewrite_pass import request_for, extract_candidate, INSTRUCTION, VERIFIED_MODELS,consume_concurrently


def response(text,stop='end_turn'):
    return {'stopReason':stop,'output':{'message':{'content':[{'text':text}]}}}


class BlindPassTests(unittest.TestCase):
    def test_four_producers_overlap_but_consumer_stays_on_main_thread(self):
        barrier=threading.Barrier(4);main=threading.get_ident();received=[];produced=[]
        lock=threading.Lock()
        def produce(row):
            barrier.wait(timeout=5)
            with lock:produced.append(row)
            return row*10
        def consume(row,value):
            self.assertEqual(threading.get_ident(),main)
            self.assertEqual(value,row*10)
            received.append(row)
        consume_concurrently(range(4),produce,consume,4)
        self.assertEqual(sorted(received),list(range(4)))
        self.assertEqual(sorted(produced),list(range(4)))

    def test_stopped_queue_never_invokes_model(self):
        stop=threading.Event();stop.set();calls=[]
        consume_concurrently(range(100),lambda row:calls.append(row),lambda *args:None,4,stop)
        self.assertEqual(calls,[])

    def test_producers_continue_while_consumer_waits(self):
        second_batch=threading.Event();produced=[];lock=threading.Lock();received=[]
        def produce(row):
            with lock:
                produced.append(row)
                if len(produced)==12:second_batch.set()
            return row
        def consume(row,result):
            if not received:self.assertTrue(second_batch.wait(timeout=5))
            received.append(row)
        consume_concurrently(range(12),produce,consume,4)
        self.assertEqual(sorted(received),list(range(12)))

    def test_every_selectable_model_is_below_32b(self):
        self.assertTrue(VERIFIED_MODELS)
        self.assertTrue(all(m['parameters_billion']<=32 for m in VERIFIED_MODELS.values()))

    def test_payload_has_only_sql_and_fixed_instructions(self):
        sql='SELECT x FROM t ORDER BY x'
        request=request_for(sql,1024)
        self.assertEqual(set(request),{'messages','inferenceConfig'})
        self.assertEqual(request['messages'],[{'role':'user','content':[{'text':INSTRUCTION+'\n<sql>\n'+sql+'\n</sql>'}]}])
        self.assertEqual(request['inferenceConfig'],{'maxTokens':1024,'temperature':0.0})

    def test_preserves_multiple_result_sets(self):
        with duckdb.connect() as con:
            sql='SELECT 1; SELECT 2'
            self.assertEqual(extract_candidate(response(sql),con,sql),sql)
            with self.assertRaises(ValueError):extract_candidate(response('SELECT 1'),con,sql)

    def test_does_not_accept_explain_as_a_faster_select(self):
        with duckdb.connect() as con:
            with self.assertRaises(ValueError):extract_candidate(response('EXPLAIN SELECT 1'),con,'SELECT 1')

    def test_rejects_truncation_and_writes(self):
        with duckdb.connect() as con:
            for r in (response('SELECT 1','max_tokens'),response('DELETE FROM t'),response('SELECT 1; COPY t TO \'x.csv\'')):
                with self.assertRaises(ValueError):extract_candidate(r,con,'SELECT 1')

    def test_explain_cannot_hide_a_write(self):
        with duckdb.connect() as con:
            with self.assertRaises(ValueError):
                extract_candidate(response('EXPLAIN ANALYZE DELETE FROM t'),con,'EXPLAIN SELECT 1')

    def test_removes_only_a_complete_markdown_fence(self):
        with duckdb.connect() as con:
            self.assertEqual(extract_candidate(response('```sql\nSELECT 1\n```'),con,'SELECT 1'),'SELECT 1')
            with self.assertRaises(duckdb.Error):extract_candidate(response('Here is a query:\n```sql\nSELECT 1\n```'),con,'SELECT 1')


if __name__=='__main__':unittest.main()
