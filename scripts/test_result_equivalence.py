import tempfile
import unittest
from pathlib import Path
import duckdb
from result_equivalence import compare_results,encode
from benchmark_blind_rewrites import regression_limit_ms,run_attempt
from execute_all_queries import execute_phase


class EquivalenceTests(unittest.TestCase):
    def compare(self,original,candidate):
        with tempfile.TemporaryDirectory() as temp,duckdb.connect() as con:
            return compare_results(con,original,candidate,temp)

    def test_unordered_rows_and_nulls_match(self):
        r=self.compare('SELECT * FROM (VALUES (1),(NULL),(1)) t(x)',
                       'SELECT * FROM (VALUES (NULL),(1),(1)) t(x)')
        self.assertEqual(r['equivalence_status'],'equivalent')

    def test_duplicate_counts_are_not_ignored(self):
        r=self.compare('SELECT * FROM (VALUES (1),(1),(2)) t(x)',
                       'SELECT * FROM (VALUES (1),(2),(2)) t(x)')
        self.assertEqual(r['equivalence_status'],'different')

    def test_output_schema_and_multiple_result_sets(self):
        self.assertEqual(self.compare('SELECT 1 AS x','SELECT 1 AS y')['equivalence_status'],'different')
        self.assertEqual(self.compare('SELECT 1;SELECT 2','SELECT 1;SELECT 3')['equivalence_status'],'different')

    def test_order_mismatch_is_not_claimed_equivalent(self):
        r=self.compare('SELECT i FROM range(3) t(i) ORDER BY i',
                       'SELECT i FROM range(3) t(i) ORDER BY i DESC')
        self.assertEqual(r['equivalence_status'],'not_verified')
        self.assertIn('order',r['equivalence_reason'])

    def test_window_order_does_not_require_output_order(self):
        r=self.compare('SELECT row_number() over(ORDER BY i) x FROM range(3) t(i)',
                       'SELECT * FROM (VALUES (3::BIGINT),(2::BIGINT),(1::BIGINT)) t(x)')
        self.assertEqual(r['equivalence_status'],'equivalent')

    def test_execution_errors_and_nanosecond_values_are_unverified(self):
        self.assertEqual(self.compare('SELECT 1','SELECT * FROM absent')['equivalence_status'],'not_verified')
        self.assertEqual(self.compare("SELECT '2020-01-01'::TIMESTAMP_NS x","SELECT '2020-01-01'::TIMESTAMP_NS x")['equivalence_status'],'not_verified')

    def test_values_are_not_lossily_rounded_or_concatenated(self):
        self.assertNotEqual(encode(('ab','c')),encode(('a','bc')))
        self.assertNotEqual(encode((1.0,)),encode((1.000000000000001,)))

    def test_four_times_limit_requires_successful_finite_original_timing(self):
        self.assertEqual(regression_limit_ms({'status':'ok','execution_ms':'5.3'}),21.2)
        for row in [{'status':'error','execution_ms':5},{'status':'ok','execution_ms':'nan'},
                    {'status':'ok','execution_ms':''},{'status':'ok','execution_ms':0}]:
            self.assertIsNone(regression_limit_ms(row))

    def test_runaway_sql_is_interrupted_by_execution_only_limit(self):
        with duckdb.connect() as con:
            result=execute_phase(con,'SELECT sum(a.i*b.i) FROM range(10000000) a(i),range(10000000) b(i)',
                                 10,execution_limit_ms=20)
            self.assertEqual(result['status'],'regression_limit')

    def task(self,sql):
        return {'query_index':1,'dataset':'test','query_id':'test','role':'original',
                'schema':'','source_path':'test.sql','executed_path':'test-candidate.sql',
                'source_sql':sql,'source_sha256':'synthetic','sql':sql,'database':':memory:',
                'plan':{'requires':[],'loads':[]}}

    def test_spawned_worker_enforces_relative_cutoff_after_startup(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);shared=root/'databases';shared.mkdir()
            task=self.task('SELECT sum(a.i*b.i) FROM range(10000000) a(i),range(10000000) b(i)')
            result,_=run_attempt(root,shared,task,'test',10,execution_limit_ms=20)
            self.assertEqual(result['status'],'regression_limit')
            self.assertEqual(result['regression_limit_ms'],20)

    def test_comparison_worker_uses_the_same_random_fixture_for_both_queries(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);shared=root/'databases';shared.mkdir()
            task=self.task('SELECT x FROM t ORDER BY x')
            task['plan']['loads']=['CREATE TABLE t AS SELECT random() x FROM range(10)']
            task['validation_original_sql']='SELECT x FROM t ORDER BY x'
            result,_=run_attempt(root,shared,task,'equivalence',10,execution_limit_ms=1000)
            self.assertEqual(result.get('equivalence_status'),'equivalent',result)


if __name__=='__main__':unittest.main()
