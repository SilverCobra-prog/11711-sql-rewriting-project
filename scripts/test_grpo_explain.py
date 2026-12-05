import json
from pathlib import Path
import tempfile
import unittest
import duckdb
from grpo_explain import analyze, bounded, load_test_inputs, prompt, POLICY, sha, training_inputs, fit_training_prompt


class ExplainInputsTests(unittest.TestCase):
    def test_real_analysis_contains_actual_operator_cardinalities_and_timing(self):
        with duckdb.connect() as con:
            text = analyze(con, 'SELECT sum(i) FROM range(20) t(i)')
            self.assertIn('EXPLAIN_ANALYZE', text)
            self.assertIn('Total Time', text)
            self.assertIn('20 rows', text)
            self.assertIn('TABLE_SCAN', text)
            with self.assertRaises(ValueError):
                analyze(con, 'CREATE TABLE x(a INT)')

    def test_explained_original_and_multiple_statements(self):
        with duckdb.connect() as con:
            text = analyze(con, 'EXPLAIN SELECT 1; SELECT 2;')
            self.assertIn('Statement 2:', text)
            self.assertEqual(text.count('EXPLAIN_ANALYZE'), 2)

    def test_frozen_training_analysis_is_reused_and_checked(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'duckrl'))
        from duckrl import env
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / 'dev.duckdb')
            duckdb.connect(db).close()
            path = Path(tmp) / 'context.jsonl'
            pool = [{'query_index': 123, 'schema': 'tpch', 'sql': 'SELECT 1'}]
            first = training_inputs(pool, {'tpch': {'dev': db}}, env, path)
            self.assertEqual(first, training_inputs(pool, {'tpch': {'dev': db}}, env, path))
            row = json.loads(path.read_text()); row['analysis'] = 'changed'
            path.write_text(json.dumps(row) + '\n')
            with self.assertRaisesRegex(ValueError, 'changed'):
                training_inputs(pool, {'tpch': {'dev': db}}, env, path)
            env._db(db).close()

    def test_test_context_requires_full_coverage_and_preserves_duplicate_prompts(self):
        tests = [{'query_index': i, 'input_sha256': sha('SELECT 1')} for i in (1, 2)]
        rows = [{**t, 'policy': POLICY, 'analysis': str(t['query_index']),
                 'analysis_sha256': sha(str(t['query_index']))} for t in tests]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'contexts.jsonl'
            path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
            self.assertEqual(load_test_inputs(path, tests), {sha('SELECT 1'): '1'})
            with self.assertRaises(ValueError):
                load_test_inputs(path, tests[:1])

    def test_token_budget_trims_only_analysis(self):
        class Tokenizer:
            def apply_chat_template(self, messages, **kwargs):
                return list(range(len(messages[0]['content']) // 4 + 20))
        sql = 'SELECT 42 AS unchanged_sql'
        messages = fit_training_prompt(sql, 'X' * 20000, Tokenizer(), 1024)
        self.assertIn(sql, messages[0]['content'])
        self.assertIn('truncated to fit', messages[0]['content'])
        self.assertLessEqual(len(Tokenizer().apply_chat_template(messages)) + 1024, 4096)
        with self.assertRaisesRegex(ValueError, 'SQL alone'):
            fit_training_prompt('SELECT ' + 'X' * 20000, 'plan', Tokenizer(), 1024)

    def test_analysis_bound_never_truncates_sql(self):
        sql = 'SELECT ' + 'x' * 20000
        text = prompt(sql, bounded('A' * 20000))
        self.assertIn(sql, text)
        self.assertIn('output truncated', text)
        with self.assertRaises(ValueError):
            prompt('SELECT 1', '')


if __name__ == '__main__':
    unittest.main()
