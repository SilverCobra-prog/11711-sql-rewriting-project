from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import duckdb
from duckrl import env


class RewardTests(unittest.TestCase):
    def test_iterative_penalty_varies_ast_and_same_plan_and_invalid_stays_minus_two(self):
        with duckdb.connect() as con, patch.object(env, '_db', return_value=con), \
                patch.object(env, 'CFG', env.Config()), patch.object(env, '_SCORE_CACHE', {}), \
                patch.object(env, '_ORIG_PLAN', {}):
            con.execute('CREATE TABLE ablation_t AS SELECT i AS v FROM range(4) t(i)')
            original = 'SELECT sum(v) AS n FROM ablation_t'
            alias = 'SELECT sum(x.v) AS n FROM ablation_t x'
            for magnitude in (0.5, 1.0, 2.0):
                env.configure_iterative_reward(magnitude)
                episode = env.IterativeRewriteEnv()
                episode.reset(sql=original, task_id='penalty', explain_analyze='cached profile')
                self.assertEqual(env.score('penalty', original, original), (-magnitude, 'trivial_ast'))
                self.assertEqual(env.score('penalty', original, alias), (-magnitude, 'same_plan'))
                self.assertEqual(env.score('bad', original, 'SELEC 1')[0], -2.0)
            for bad in (-1.0, float('nan'), float('inf')):
                with self.assertRaises(ValueError):
                    env.configure_iterative_reward(bad)

    def test_parallel_verification_finishes_before_any_timing_and_deduplicates(self):
        active = 0
        peak = 0
        lock = threading.Lock()
        checks = []
        def verify(t, o, r):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                checks.append((t, o, r))
            time.sleep(.02)
            with lock:
                active -= 1
            return ((t, o, r, {}, {}), None)
        def score(t, o, r, verified=None):
            self.assertEqual(active, 0)
            self.assertEqual(verified[0][:3], (t, o, r))
            return (0, r)
        items = [('a', 'SELECT 1', 'SELECT 1'), ('b', 'SELECT 2', 'SELECT 2')]
        with patch.object(env, '_verify_rewrite', side_effect=verify), \
                patch.object(env, '_score', side_effect=score), patch.object(env, '_SCORE_CACHE', {}):
            results = env.score_batch(items + [items[0]], workers=2)
        self.assertEqual(peak, 2)
        self.assertEqual(len(checks), 2)
        self.assertEqual(results, [(0, 'SELECT 1'), (0, 'SELECT 2'), (0, 'SELECT 1')])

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

    def test_disk_verification_interrupts_runaway_aggregate_and_reuses_connection(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
        with duckdb.connect(config={'threads': 1}) as con, \
                patch.object(env, 'CFG', env.Config(exact_disk_comparison=True)):
            started = time.monotonic()
            status, detail = env.compare(con, 'SELECT 1 AS x',
                'SELECT sum(a.i * b.i) AS x FROM range(10000000) a(i), range(10000000) b(i)',
                False, 0.05)
            self.assertEqual(status, 'rew_timeout')
            self.assertIn('budget exceeded', detail)
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(env.compare(con, 'SELECT 1 AS x', 'SELECT 1 AS x', False, 1)[0], 'match')

    def test_iterative_first_candidate_timeout_ends_trajectory_and_locks_reward(self):
        agent = env.IterativeRewriteEnv()
        agent.original = 'SELECT 1 AS x'
        agent.task_id = 'timeout'
        agent.submitted = None
        agent.calls = 0
        agent._candidate_sql = set()
        with duckdb.connect() as con, patch.object(env, 'compare', return_value=('rew_timeout', 'budget exceeded')):
            agent._cur = con
            feedback = agent.check_results('SELECT 2 AS x')
            self.assertIn('Episode closed', feedback)
            self.assertTrue(agent._verification_timed_out)
            self.assertEqual(agent.outcome, 'verification_timeout')
            self.assertEqual(env.reward_env([agent]), [-2.0])
            self.assertEqual(len(agent._candidate_sql), 1)
            with self.assertRaises(ValueError):
                agent.check_results('SELECT 3 AS x')
            with self.assertRaises(ValueError):
                agent.submit('SELECT 1 AS x')
            self.assertEqual(env.reward_env([agent]), [-2.0])

    def test_disk_verification_errors_receive_failure_reward(self):
        with duckdb.connect() as con, patch.object(env, '_db', return_value=con), \
                patch.object(env, 'CFG', env.Config(verify_timeout_s=60)), \
                patch.object(env, 'compare', return_value=('rew_error', 'Rewrite execution budget exceeded')) as compare:
            verified, failure = env._verify_rewrite('timeout', 'SELECT 1 AS x', 'SELECT 2 AS x')
            self.assertIsNone(verified)
            self.assertEqual(failure[0], -2.0)
            self.assertIn('verification_error', failure[1])
            self.assertEqual(compare.call_args.args[-1], 60)

    def test_explicit_query_deadlines_still_start_and_cancel_timer(self):
        cur = Mock()
        cur.fetchall.return_value = [(1,)]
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


class PlanFingerprintTests(unittest.TestCase):
    ORIGINAL = ("SELECT g, count(*) AS n FROM t WHERE id IN (SELECT id FROM t WHERE v > 500) "
                "GROUP BY g ORDER BY g")
    ALIASED = ("SELECT x.g, count(*) AS n FROM t AS x WHERE x.id IN (SELECT y.id FROM t AS y "
               "WHERE y.v > 500) GROUP BY x.g ORDER BY x.g")

    @classmethod
    def setUpClass(cls):
        cls.con = duckdb.connect()
        cls.con.execute("CREATE TABLE t AS SELECT i AS id, i % 97 AS g, (i * 7) % 1000 AS v, "
                        "'a.b' AS s FROM range(2000) r(i)")

    def fingerprint(self, sql):
        return env.plan_fingerprint(self.con, sql)

    def test_alias_rename_with_order_by_shares_the_original_plan(self):
        # DuckDB prints ORDER BY with the query's alias ("x.g"); that alone must not
        # make an alias-only rewrite look like a new plan and escape same_plan_penalty.
        self.assertEqual(self.fingerprint(self.ALIASED), self.fingerprint(self.ORIGINAL))

    def test_a_different_plan_still_differs(self):
        better = "SELECT g, count(*) AS n FROM t WHERE v > 500 GROUP BY g ORDER BY g"
        self.assertNotEqual(self.fingerprint(better), self.fingerprint(self.ORIGINAL))

    def test_string_literals_with_dots_are_not_rewritten(self):
        self.assertNotEqual(self.fingerprint("SELECT count(*) FROM t WHERE s = 'a.b'"),
                            self.fingerprint("SELECT count(*) FROM t WHERE s = 'c.b'"))

    def test_unqualify_keeps_literals_and_numbers(self):
        self.assertEqual(env._unqualify("x.g ASC, timing.main.t.v, 'a.b', 1.5"), "g ASC, v, 'a.b', 1.5")


if __name__ == '__main__':
    unittest.main()
