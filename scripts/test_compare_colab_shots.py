import unittest

from compare_colab_shots import comparison


class ShotComparisonTests(unittest.TestCase):
    def test_mismatches_and_errors_remain_in_denominator_without_speedup(self):
        base = {'input_sql': 'SELECT 1', 'dataset': 'sqlstorm', 'query_id': 'q', 'split': 'id_test',
            'generation_status': 'generated', 'rewritten_status': 'ok',
            'equivalence_status': 'equivalent', 'rewritten_execution_ms': '20'}
        zero = {1: dict(base), 2: dict(base), 3: dict(base)}
        few = {1: {**base, 'rewritten_execution_ms': '10'},
            2: {**base, 'equivalence_status': 'different', 'rewritten_execution_ms': '1'},
            3: {**base, 'rewritten_status': 'error', 'rewritten_execution_ms': ''}}
        rows, summary = comparison(zero, few)
        self.assertEqual(len(rows), 3)
        self.assertEqual(summary['both_equivalent_timing_pairs'], 1)
        self.assertEqual(summary['geometric_mean_speedup_three_shot_over_zero_shot'], 2)
        self.assertEqual(rows[1]['speedup_three_shot_over_zero_shot'], '')
        self.assertEqual(rows[2]['speedup_three_shot_over_zero_shot'], '')

    def test_reject_different_population_and_changed_sql(self):
        with self.assertRaisesRegex(ValueError, 'populations'):
            comparison({1: {}}, {})
        with self.assertRaisesRegex(ValueError, 'SQL differs'):
            comparison({1: {'input_sql': 'SELECT 1'}}, {1: {'input_sql': 'SELECT 2'}})


if __name__ == '__main__':
    unittest.main()
