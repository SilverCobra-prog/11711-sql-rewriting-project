"""Verify that slow queries cannot stay ahead of untouched queries indefinitely."""
import unittest
from run_fair_benchmarks import FairQueue


class FairQueueTests(unittest.TestCase):
    def test_slow_case_moves_behind_every_untouched_case(self):
        queue=FairQueue([1,2,3],[])
        self.assertEqual(queue.pop(),('first',1))
        self.assertEqual(queue.finish('first',1,{'status':'timeout'})['status'],'deferred')
        self.assertEqual(queue.pop(),('first',2))
        queue.finish('first',2,{'status':'ok'})
        self.assertEqual(queue.pop(),('first',3))
        self.assertEqual(queue.pop(),('retry',1))

    def test_retry_timeout_is_terminal(self):
        queue=FairQueue([], [1])
        self.assertEqual(queue.pop(),('retry',1))
        self.assertEqual(queue.finish('retry',1,{'status':'timeout'})['status'],'timeout')
        self.assertIsNone(queue.pop())

    def test_previously_slow_queries_wait_for_untouched_cases(self):
        queue=FairQueue([2,3],[1])
        self.assertEqual(queue.pop(),('first',2))
        queue.finish('first',2,{'status':'timeout'})
        self.assertEqual(queue.pop(),('first',3))
        self.assertEqual(queue.pop(),('retry',1))
        self.assertEqual(queue.pop(),('retry',2))
        self.assertIsNone(queue.pop())

    def test_errors_do_not_create_retries(self):
        queue=FairQueue([1],[])
        queue.pop()
        self.assertEqual(queue.finish('first',1,{'status':'error'})['status'],'error')
        self.assertIsNone(queue.pop())


if __name__=='__main__':unittest.main()
