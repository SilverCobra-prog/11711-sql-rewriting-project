import json
from pathlib import Path
import tempfile
import unittest

from finish_manual_training_review import correction_attempts, review_hash


class CorrectionAttemptsTests(unittest.TestCase):
    def prepare(self, directory):
        review = dict(query_index=7, decision='candidate', candidate_sql='SELECT 1',
                      reasoning='An individually reviewed correction', input_sha256='source', author='test')
        (directory / 'correction.json').write_text(json.dumps(review))
        request = dict(query_index=7, review_file='correction.json', review_sha256=review_hash(review))
        (directory / 'retry_requests.json').write_text(json.dumps([request]))
        return review

    def test_resume_keeps_one_immutable_attempt(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            review = self.prepare(directory)
            first = list(correction_attempts(directory))
            self.assertEqual(first, list(correction_attempts(directory)))
            self.assertEqual([review], [json.loads(line) for line in (first[0] / 'reviews.jsonl').read_text().splitlines()])

    def test_changed_correction_is_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            review = self.prepare(directory)
            review['candidate_sql'] = 'SELECT 2'
            (directory / 'correction.json').write_text(json.dumps(review))
            with self.assertRaisesRegex(ValueError, 'checksum/index'):
                list(correction_attempts(directory))

    def test_changed_existing_attempt_is_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            self.prepare(directory)
            attempt = list(correction_attempts(directory))[0]
            (attempt / 'reviews.jsonl').write_text('{}\n')
            with self.assertRaisesRegex(ValueError, 'changed after creation'):
                list(correction_attempts(directory))


if __name__ == '__main__':
    unittest.main()
