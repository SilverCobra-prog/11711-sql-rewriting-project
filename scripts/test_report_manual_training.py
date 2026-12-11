import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from report_manual_training import report


class RetryReportTests(unittest.TestCase):
    def setup_case(self, directory, first_win=False):
        split, output = directory / 'split', directory / 'output'
        split.mkdir(); output.mkdir()
        row = dict(query_index=1, dataset='test', schema='test', query_id='test',
                   source_path='test.sql', input_sha256='input')
        first = dict(query_index=1, input_sha256='input', decision='candidate',
                     candidate_sql='SELECT 1 AS x', reasoning='Initial candidate', author='manual')
        fixed = {**first, 'candidate_sql': 'SELECT 1+0 AS x', 'reasoning': 'Corrected candidate'}
        def digest(r): return hashlib.sha256(json.dumps(r, sort_keys=True).encode()).hexdigest()
        measured = dict(query_index=1, review_sha256=digest(first), status='error',
                        qualified_improvement=False)
        if first_win:
            measured.update(status='ok', equivalence_status='equivalent', qualified_improvement=True,
                            paired_speedup=1.5, confirmation=dict(paired_speedup=1.6))
        (split / 'train.jsonl').write_text(json.dumps(row) + '\n')
        (output / 'reviews.jsonl').write_text(json.dumps(first) + '\n')
        (output / 'measurements.jsonl').write_text(json.dumps(measured) + '\n')
        (output / 'protocol.json').write_text('{}')
        (output / 'retry_requests.json').write_text(json.dumps([dict(query_index=1, review_sha256=digest(fixed))]))
        retry = output / 'retries/fix-1'; retry.mkdir(parents=True)
        (retry / 'reviews.jsonl').write_text(json.dumps(fixed) + '\n')
        (retry / 'protocol.json').write_text('{}')
        return split, output, retry, fixed, digest(fixed)

    def test_retry_resolves_pending_coverage_without_erasing_initial_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            split, output, retry, fixed, digest = self.setup_case(Path(temporary))
            original = (output / 'measurements.jsonl').read_bytes()
            self.assertFalse(report(split, output)['coverage_complete'])
            (retry / 'measurements.jsonl').write_text(json.dumps(dict(query_index=1,
                review_sha256=digest, status='ok', equivalence_status='equivalent',
                qualified_improvement=True, paired_speedup=1.2, confirmation=dict(paired_speedup=1.3))) + '\n')
            result = report(split, output)
            self.assertTrue(result['coverage_complete'])
            self.assertEqual(result['confirmed_improvements_over_1_1'], 1)
            self.assertEqual(json.loads((output / 'verified_improvements.jsonl').read_text()), fixed)
            self.assertEqual((output / 'measurements.jsonl').read_bytes(), original)

    def test_failed_retry_does_not_discard_an_existing_verified_improvement(self):
        with tempfile.TemporaryDirectory() as temporary:
            split, output, retry, fixed, digest = self.setup_case(Path(temporary), first_win=True)
            (retry / 'measurements.jsonl').write_text(json.dumps(dict(query_index=1,
                review_sha256=digest, status='error', qualified_improvement=False)) + '\n')
            result = report(split, output)
            self.assertEqual(result['confirmed_improvements_over_1_1'], 1)
            self.assertEqual(json.loads((output / 'verified_improvements.jsonl').read_text())['candidate_sql'], 'SELECT 1 AS x')

    def test_mismatched_retry_evidence_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            split, output, retry, fixed, digest = self.setup_case(Path(temporary))
            (retry / 'measurements.jsonl').write_text(json.dumps(dict(query_index=1, review_sha256='changed')) + '\n')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                report(split, output)


if __name__ == '__main__':
    unittest.main()
