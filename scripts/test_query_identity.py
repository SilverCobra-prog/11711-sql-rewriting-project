import unittest
from verify_rewrite_results import exact_query_identity


class QueryIdentityTests(unittest.TestCase):
    def row(self, **extra):
        return {'generation_status': 'generated', 'baseline_status': 'ok',
                'rewritten_status': 'ok', 'input_sql': 'SELECT random() AS x',
                'rewritten_sql': ' SELECT random() AS x\n', **extra}

    def test_exact_text_is_semantic_identity_not_execution_equality(self):
        result = exact_query_identity(self.row())
        self.assertEqual(result['equivalence_status'], 'equivalent')
        self.assertEqual(result['equivalence_scope'], 'identical_sql_semantics')

    def test_never_normalizes_real_edits_or_unexecuted_sql(self):
        for change in [dict(rewritten_sql='SELECT random() AS y'),
                       dict(input_sql="SELECT 'A'", rewritten_sql="SELECT 'a'"),
                       dict(rewritten_sql='select random() AS x'),
                       dict(generation_status='invalid_generation'),
                       dict(baseline_status='error'), dict(rewritten_status='error'),
                       dict(input_sql='', rewritten_sql='')]:
            with self.subTest(change=change):
                self.assertIsNone(exact_query_identity(self.row(**change)))


if __name__ == '__main__': unittest.main()
