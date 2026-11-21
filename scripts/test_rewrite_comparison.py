"""Keep generation time, query time and correctness claims distinct in exports."""
import unittest
from benchmark_blind_rewrites import comparison


class ComparisonTests(unittest.TestCase):
    def test_ratio_does_not_claim_correct_optimization(self):
        row=dict(query_index=1,dataset='test',query_id='q1',role='original',request_key='r',input_sql='SELECT 1')
        result=comparison(row,{'status':'generated','generation_ms':900,'candidate_sql':'SELECT 1'},
                          {'status':'ok','execution_ms':'20'},{'status':'ok','execution_ms':10})
        self.assertEqual(result['generation_ms'],900)
        self.assertEqual(result['execution_ratio_baseline_over_rewrite'],2)
        self.assertEqual(result['equivalence_status'],'not_checked')
        self.assertFalse(result['optimization_verified'])

    def test_errors_have_no_successful_latency_ratio(self):
        row=dict(query_index=1,dataset='test',query_id='q1',role='original',request_key='r',input_sql='SELECT 1')
        result=comparison(row,{}, {'status':'ok','execution_ms':'20'},{'status':'error'})
        self.assertNotIn('execution_ratio_baseline_over_rewrite',result)
        self.assertIsNone(result['rewritten_execution_ms'])


if __name__=='__main__':unittest.main()
