from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import duckdb
from duckrl import env
from duckrl.sql_budget import SQLBudgetedIterativeRewriteEnv


class SQLBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = str(Path(self.temp.name) / 'fixture.duckdb')
        duckdb.connect(self.database).close()
        self.config = patch.object(env, 'CFG', env.Config(
            sql_wall_budget_s=10, exact_disk_comparison=True, verify_timeout_s=60))
        self.config.start()
        self.tasks = patch.object(env, '_TASK_DBS', {})
        self.tasks.start()
        env.register_task_dbs('budget', self.database, self.database, [])
        self.episode = SQLBudgetedIterativeRewriteEnv()

    def tearDown(self):
        self.episode._shutdown()
        self.tasks.stop()
        self.config.stop()
        self.temp.cleanup()

    def reset(self):
        return self.episode.reset(sql='SELECT 1 AS x', task_id='budget', explain_analyze='cached profile')

    def test_generation_wait_is_excluded_and_final_reward_preserved(self):
        self.assertIn('cached profile', self.reset())
        used = self.episode._sql_wall_used_s
        time.sleep(.05)  # Model-side work between SQL calls is not charged.
        self.assertEqual(self.episode._sql_wall_used_s, used)
        self.assertIn('MATCH', self.episode.check_results('SELECT 1 AS x'))
        self.episode.submit('SELECT 1 AS x')
        self.assertEqual(env.reward_env([self.episode]), [-1.0])
        self.assertEqual(self.episode.outcome, 'trivial_ast')

    def test_selected_penalty_survives_spawned_worker_reset(self):
        for magnitude in (0.5, 2.0):
            with self.subTest(magnitude=magnitude):
                self.episode._shutdown()
                env.configure_iterative_reward(magnitude)
                self.reset()
                self.episode.submit('SELECT 1 AS x')
                self.assertEqual(env.reward_env([self.episode]), [-magnitude])

    def test_wall_budget_kills_runaway_worker_and_resets_for_next_query(self):
        self.reset()
        self.episode._sql_wall_used_s = self.episode._sql_wall_budget_s - .05
        process = self.episode._process
        workspace = Path(self.episode._workspace.name)
        started = time.monotonic()
        feedback = self.episode.check_results(
            'SELECT sum(a.i*b.i) AS x FROM range(10000000) a(i), range(10000000) b(i)')
        self.assertLess(time.monotonic() - started, 3)
        self.assertIn('budget exhausted', feedback)
        self.assertTrue(process._closed)
        self.assertFalse(workspace.exists())
        self.assertTrue(self.episode._verification_timed_out)
        self.assertEqual(self.episode.outcome, 'sql_wall_timeout')
        self.assertEqual(env.reward_env([self.episode]), [-2.0])
        with self.assertRaises(ValueError):
            self.episode.submit('SELECT 1 AS x')
        self.reset()
        self.assertFalse(self.episode._verification_timed_out)
        self.assertLess(self.episode._sql_wall_used_s, 10)
        self.assertIn('MATCH', self.episode.check_results('SELECT 1 AS x'))

    def test_shared_budget_expired_before_next_call_does_not_execute_sql(self):
        self.reset()
        self.episode._sql_wall_used_s = 10
        self.assertIn('budget exhausted', self.episode.profile_query('SELECT 1 AS x'))
        self.assertEqual(self.episode.reward, -2.0)
        self.assertIsNone(self.episode._process)


if __name__ == '__main__':
    unittest.main()
