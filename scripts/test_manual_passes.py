import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from manual_passes import load_evidence, plan, qualified, review_hash
from report_manual_training import report
from run_manual_multi_pass import atomic_jsonl, ingest_pass, prepare


class ManualPassTests(unittest.TestCase):
    def fixture(self, root, winner=False, initial_no_candidate=False):
        output, split = root / 'output', root / 'split'
        output.mkdir(); split.mkdir()
        sql = 'SELECT 1 AS x'
        row = dict(query_index=7, dataset='test', schema='test', query_id='q',
                   sql=sql, source_path='q.sql', input_sha256=hashlib.sha256(sql.encode()).hexdigest())
        review = dict(query_index=7, input_sha256=row['input_sha256'],
                      author='manual', reasoning='Initial manual review', decision='candidate',
                      candidate_sql='SELECT 1+0 AS x')
        if initial_no_candidate:
            review.pop('candidate_sql'); review['decision'] = 'no_safe_candidate_identified'
        measured = dict(query_index=7, review_sha256=review_hash(review),
                        status='no_candidate' if initial_no_candidate else 'ok',
                        equivalence_status='equivalent', qualified_improvement=winner,
                        paired_speedup=1.4 if winner else 0.8,
                        confirmation=dict(paired_speedup=1.3) if winner else None)
        atomic_jsonl(split / 'train.jsonl', [row])
        atomic_jsonl(output / 'reviews.jsonl', [review])
        atomic_jsonl(output / 'measurements.jsonl', [measured])
        (output / 'protocol.json').write_text('{}')
        (output / 'pass_policy.json').write_text('{"max_total_passes":3}')
        return output, split, row, review

    def next_review(self, row, previous, number=2):
        return dict(query_index=7, input_sha256=row['input_sha256'], author='manual_pass',
                    reasoning='A different individually reviewed approach', decision='candidate',
                    candidate_sql='SELECT '+('1*1' if number == 2 else '1/1')+' AS x',
                    manual_pass=number, prior_review_sha256=review_hash(previous))

    def publish(self, output, review):
        atomic_jsonl(output / 'passes' / f"pass-{review['manual_pass']}" /
                     'agent_reviews' / 'chunk.reviews.jsonl', [review])

    def measure(self, output, review, win=False):
        path = output / 'passes' / f"pass-{review['manual_pass']}"
        (path / 'protocol.json').write_text('{}')
        atomic_jsonl(path / 'measurements.jsonl', [dict(query_index=7,
            review_sha256=review_hash(review), status='ok', equivalence_status='equivalent',
            qualified_improvement=win, paired_speedup=1.5 if win else 0.9,
            confirmation=dict(paired_speedup=1.2) if win else None)])

    def test_initial_confirmed_winner_never_enters_another_pass(self):
        with tempfile.TemporaryDirectory() as name:
            output, split, row, initial = self.fixture(Path(name), winner=True)
            evidence, plans, counts = prepare([row], output)
            self.assertEqual(plans[7]['stage'], 'confirmed')
            self.assertFalse(any(counts.values()))
            self.assertTrue(report(split, output)['coverage_complete'])

    def test_third_pass_requires_completed_unsuccessful_second_pass(self):
        with tempfile.TemporaryDirectory() as name:
            output, split, row, initial = self.fixture(Path(name), initial_no_candidate=True)
            self.assertFalse(report(split, output)['coverage_complete'])
            second = self.next_review(row, initial)
            self.publish(output, second); ingest_pass([row], output, 2)
            self.assertEqual(plan([row], load_evidence(output), 3)[7],
                             dict(stage='pending_benchmark', pass_number=2))
            self.measure(output, second)
            self.assertEqual(plan([row], load_evidence(output), 3)[7],
                             dict(stage='pending_manual_review', pass_number=3))
            third = self.next_review(row, second, 3)
            self.publish(output, third); ingest_pass([row], output, 3)
            self.measure(output, third)
            summary = report(split, output)
            self.assertTrue(summary['coverage_complete'])
            self.assertEqual(summary['exhausted_without_verified_improvement'], 1)

    def test_second_pass_win_stops_third_and_keeps_original_evidence(self):
        with tempfile.TemporaryDirectory() as name:
            output, split, row, initial = self.fixture(Path(name))
            original = (output / 'measurements.jsonl').read_bytes()
            second = self.next_review(row, initial)
            self.publish(output, second); ingest_pass([row], output, 2)
            self.measure(output, second, win=True)
            self.assertEqual(plan([row], load_evidence(output), 3)[7]['stage'], 'confirmed')
            summary = report(split, output)
            self.assertTrue(summary['coverage_complete'])
            self.assertEqual(summary['confirmed_improvements_over_1_1'], 1)
            self.assertEqual((output / 'measurements.jsonl').read_bytes(), original)

    def test_stale_prior_hash_and_reformatted_prior_candidate_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            output, split, row, initial = self.fixture(Path(name))
            second = self.next_review(row, initial)
            second['prior_review_sha256'] = 'stale'
            self.publish(output, second)
            with self.assertRaisesRegex(ValueError, 'checksum'):
                ingest_pass([row], output, 2)
            second['prior_review_sha256'] = review_hash(initial)
            second['candidate_sql'] = 'SELECT 1 + 0 AS x;'
            self.publish(output, second)
            with self.assertRaisesRegex(ValueError, 'repeats'):
                ingest_pass([row], output, 2)

    def test_fast_first_round_with_failed_confirmation_is_not_a_win(self):
        self.assertFalse(qualified(dict(status='ok', equivalence_status='equivalent',
            qualified_improvement=True, paired_speedup=2.0, confirmation=dict(paired_speedup=1.05))))

    def test_protocol_drift_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            output, split, row, initial = self.fixture(Path(name))
            second = self.next_review(row, initial)
            self.publish(output, second); ingest_pass([row], output, 2)
            self.measure(output, second)
            (output / 'passes/pass-2/protocol.json').write_text('{"threads":99}')
            with self.assertRaisesRegex(ValueError, 'protocol differs'):
                load_evidence(output)


if __name__ == '__main__':
    unittest.main()
