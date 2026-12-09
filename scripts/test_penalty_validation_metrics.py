import unittest
from measure_penalty_validation import summary


class ValidationMetricTests(unittest.TestCase):
    def test_total_reduction_uses_latency_sums_and_retains_slower_rewrites(self):
        rows=[dict(equivalent=True,speedup=2.,original_ms=1000.,policy_ms=500.,confirmed_over_1p1=True),
              dict(equivalent=True,speedup=.5,original_ms=100.,policy_ms=200.),
              dict(equivalent=False,speedup=None,original_ms=50.,policy_ms=50.)]
        r=summary(rows,expected=3)
        self.assertAlmostEqual(r['geometric_mean_speedup'],1.)
        self.assertAlmostEqual(r['total_time_reduction'],1-750/1150)
        self.assertEqual((r['faster'],r['slower'],r['faster_more_than_1p1x']),(1,1,1))
        self.assertAlmostEqual(r['equivalence_rate'],2/3)

    def test_missing_cases_never_disappear_from_equivalence_denominator(self):
        r=summary([dict(equivalent=True,speedup=1.,original_ms=10.,policy_ms=10.)],expected=100)
        self.assertFalse(r['complete'])
        self.assertEqual(r['equivalence_rate'],.01)
        self.assertEqual(r['median_speedup'],1.)
        self.assertEqual(r['total_time_reduction'],0.)

    def test_timing_failure_keeps_equivalence_but_not_a_fabricated_speedup(self):
        r=summary([dict(equivalent=True,speedup=None,original_ms=10.,policy_ms=10.)],expected=1)
        self.assertEqual(r['equivalent'],1)
        self.assertEqual(r['timed_equivalent'],0)
        self.assertIsNone(r['median_speedup'])


if __name__=='__main__':unittest.main()
