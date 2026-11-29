from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import duckdb
from duckrl import env


class RewardTests(unittest.TestCase):
    def test_bad_outputs_are_minus_two_and_unchanged_stays_zero(self):
        self.assertEqual(env.score('empty', 'SELECT 1', None), (-2.0, 'no_submission'))
        with duckdb.connect() as con, patch.object(env, '_db', return_value=con), \
                patch.object(env, 'CFG', env.Config()), patch.object(env, '_SCORE_CACHE', {}):
            self.assertEqual(env.score('noop', 'SELECT 1', 'SELECT 1')[0], 0.0)
            self.assertEqual(env.score('invalid', 'SELECT 1', 'SELEC 1')[0], -2.0)
            self.assertEqual(env.score('wrong', 'SELECT 1', 'SELECT 2')[0], -2.0)
        agent = env.RewriteEnv()
        agent.submitted = None
        self.assertEqual(env.reward_env([agent]), [-2.0])

    def test_completion_tokens_do_not_change_reward_including_noop_and_failure(self):
        completions = ['<sql>SELECT 1</sql>'] * 3
        for reward in (0.65, 0.0, -0.25, -1.0):
            with self.subTest(reward=reward), patch.object(env, 'score', return_value=(reward, 'checked')):
                self.assertEqual(env.reward_single(completions, ['SELECT 1'] * 3, ['t'] * 3,
                    completion_ids=[[], [0] * 500, [0] * 4000]), [reward] * 3)
                self.assertEqual(env.reward_single(completions, ['SELECT 1'] * 3, ['t'] * 3), [reward] * 3)

    def test_verification_has_no_default_deadline_and_preserves_result_checking(self):
        self.assertIsNone(env.Config().verify_timeout_s)
        with duckdb.connect() as con, patch.object(env.threading, 'Timer') as timer:
            self.assertEqual(env.compare(con, 'SELECT 1', 'SELECT 1', False, None)[0], 'match')
            self.assertEqual(env.compare(con, 'SELECT 1', 'SELECT 2', False, None)[0], 'mismatch')
            self.assertEqual(env.compare(con, 'SELECT 1', 'SELECT 1 UNION ALL SELECT 1', False, None)[0], 'mismatch')
            timer.assert_not_called()

    def test_explicit_query_deadlines_still_start_and_cancel_timer(self):
        cur = Mock()
        cur.execute.return_value.fetchall.return_value = [(1,)]
        with patch.object(env.threading, 'Timer') as timer:
            self.assertEqual(env._run(cur, 'SELECT 1', 2.0)[0], [(1,)])
            timer.assert_called_once_with(2.0, cur.interrupt)
            timer.return_value.start.assert_called_once()
            timer.return_value.cancel.assert_called_once()

    def test_agent_result_check_uses_verification_deadline_not_profiling_deadline(self):
        agent = env.RewriteEnv()
        agent.original = 'SELECT 1'
        agent._cur = Mock()
        with patch.object(agent, '_guard'), patch.object(env, 'parse_select', return_value={}), \
                patch.object(env, 'is_ordered', return_value=False), \
                patch.object(env, 'compare', return_value=('match', 'one row')) as compare, \
                patch.object(env, 'CFG', env.Config(tool_timeout_s=0.01)):
            self.assertEqual(agent.check_results('SELECT 1'), 'MATCH: one row')
            self.assertIsNone(compare.call_args.args[-1])


if __name__ == '__main__':
    unittest.main()
