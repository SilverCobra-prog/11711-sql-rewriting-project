# /// script
# dependencies = ["duckdb==1.4.3"]
# ///
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import duckdb
from benchmark_manual_training import evaluate


class ManualBenchmarkTests(unittest.TestCase):
    def test_schema_and_duplicate_mismatches_do_not_reach_timing(self):
        with tempfile.TemporaryDirectory() as directory, duckdb.connect() as con:
            with patch('benchmark_manual_training.measure') as measure:
                result = evaluate(con, 'SELECT 1 AS x', 'SELECT 1 AS y', directory)
                self.assertEqual(result['equivalence_status'], 'different')
                self.assertFalse(result['qualified_improvement'])
                result = evaluate(con, 'SELECT 1 AS x UNION ALL SELECT 1 AS x',
                                  'SELECT 1 AS x', directory)
                self.assertEqual(result['equivalence_status'], 'different')
                measure.assert_not_called()

    def test_success_requires_strictly_over_threshold_in_both_measurements(self):
        for first, second, expected in [(1.1, 2, False), (1.2, 1.1, False), (1.2, 1.3, True)]:
            with self.subTest(first=first, second=second), tempfile.TemporaryDirectory() as directory, duckdb.connect() as con:
                records = [dict(status='ok', paired_speedup=first), dict(status='ok', paired_speedup=second)]
                with patch('benchmark_manual_training.measure', side_effect=records):
                    result = evaluate(con, 'SELECT 1 AS x', 'SELECT 1+0 AS x', directory)
                self.assertEqual(result['qualified_improvement'], expected)

    def test_identical_sql_cannot_be_a_timing_win(self):
        with tempfile.TemporaryDirectory() as directory, duckdb.connect() as con:
            with patch('benchmark_manual_training.measure') as measure:
                result = evaluate(con, 'SELECT 1 AS x', '-- comment\nselect 1 as X;', directory)
                self.assertEqual(result['status'], 'unchanged')
                self.assertFalse(result['qualified_improvement'])
                measure.assert_not_called()

    def test_real_paired_timing_and_null_preservation(self):
        with tempfile.TemporaryDirectory() as directory, duckdb.connect() as con:
            con.execute('CREATE TABLE t AS SELECT CASE WHEN i%5=0 THEN NULL ELSE i END x FROM range(1000) r(i)')
            result = evaluate(con, 'SELECT count(*) FROM t WHERE x IS NOT NULL',
                              'SELECT count(x) AS "count_star()" FROM t', directory, repeats=3)
            self.assertEqual(result['equivalence_status'], 'equivalent')
            self.assertEqual(result['repeats'], 3)
            self.assertTrue(result['optimizer_enabled'])
            self.assertEqual(len(result['samples_ms']['original']), 3)


if __name__ == '__main__':
    unittest.main()
