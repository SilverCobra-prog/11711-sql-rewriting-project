"""Verify prompt isolation and safe, single-response extraction without any API calls."""
import unittest
import duckdb
from blind_rewrite_pass import request_for, extract_candidate, INSTRUCTION, VERIFIED_MODELS


def response(text,stop='end_turn'):
    return {'stopReason':stop,'output':{'message':{'content':[{'text':text}]}}}


class BlindPassTests(unittest.TestCase):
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
