import json
from pathlib import Path
import tempfile
import unittest

from colab_zero_shot import EXPERIMENT, MODEL, REVISION, digest, import_results, prepare, save, validate_record


class ColabImportTests(unittest.TestCase):
    def test_import_rebuilds_paths_and_preserves_candidate_without_feedback(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, target = Path(temporary) / 'drive', Path(temporary) / 'local'
            _, requests, receipt = prepare(source)
            row = requests[0]
            save(source / 'colab_protocol.json', {'experiment': EXPERIMENT,
                'test_manifest_sha256': receipt['test_manifest_sha256']})
            record = {'request_key': row['request_key'], 'input_sha256': row['input_sha256'],
                'model_id': MODEL, 'model_revision': REVISION, 'experiment': EXPERIMENT,
                'status': 'generated', 'candidate_sql': 'SELECT 42;',
                'candidate_sha256': digest('SELECT 42;')}
            save(source / 'responses' / (row['request_key'] + '.json'), record)
            import_results(source, target)
            copied = json.loads((target / 'responses' / (row['request_key'] + '.json')).read_text())
            self.assertEqual(copied, record)
            self.assertFalse((target / 'generation_complete.json').exists())
            local = json.loads((target / 'inputs.jsonl').read_text().splitlines()[0])
            self.assertTrue(local['task']['executed_path'].startswith(str(target)))
            # A later candidate may never replace the original first response.
            changed = {**record, 'candidate_sql': 'SELECT 43;', 'candidate_sha256': digest('SELECT 43;')}
            save(source / 'responses' / (row['request_key'] + '.json'), changed)
            with self.assertRaisesRegex(ValueError, 'earlier saved response'):
                import_results(source, target)

    def test_rejects_other_model_and_corrupted_candidate(self):
        row = {'request_key': 'k', 'input_sha256': 's'}
        record = {**row, 'model_id': MODEL, 'model_revision': REVISION, 'experiment': EXPERIMENT,
                  'status': 'generated', 'candidate_sql': 'SELECT 1', 'candidate_sha256': 'wrong'}
        with self.assertRaisesRegex(ValueError, 'checksum'): validate_record(row, record)
        record['model_revision'] = 'other'
        with self.assertRaisesRegex(ValueError, 'provenance'): validate_record(row, record)


if __name__ == '__main__': unittest.main()
