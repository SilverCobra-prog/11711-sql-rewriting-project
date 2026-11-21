import unittest
from summarize_rewrite_timings import timing_row,summarize


class TimingTests(unittest.TestCase):
    def row(self,baseline=20,rewrite=10,equivalence='equivalent',status='ok'):
        return timing_row(dict(baseline_execution_ms=baseline,rewritten_execution_ms=rewrite,
            baseline_status='ok',rewritten_status=status,equivalence_status=equivalence))

    def test_speedup_and_percent_use_execution_not_generation_time(self):
        row=self.row()
        self.assertEqual(row['time_saved_ms'],10)
        self.assertEqual(row['time_reduction_percent'],50)
        self.assertEqual(row['speedup_baseline_over_rewrite'],2)

    def test_different_and_unverified_outputs_do_not_count_as_improvements(self):
        rows=[self.row(),self.row(1000,1,'different'),self.row(1000,1,'not_verified'),self.row(20,40)]
        result=summarize(rows)
        self.assertEqual(result['correctness_qualified_queries'],2)
        self.assertEqual(result['faster_equivalent'],1)
        self.assertEqual(result['slower_equivalent'],1)
        self.assertEqual(result['time_saved_total_ms'],-10)

    def test_failures_and_nonfinite_times_have_no_speedup(self):
        for row in (self.row(status='regression_limit'),self.row(baseline='nan'),self.row(rewrite=0)):
            self.assertEqual(row['speedup_baseline_over_rewrite'],'')
            self.assertFalse(row['correctness_qualified'])


if __name__=='__main__':unittest.main()
