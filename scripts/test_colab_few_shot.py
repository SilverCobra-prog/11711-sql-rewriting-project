import json
from pathlib import Path
import tempfile
import unittest

from colab_few_shot import (EXAMPLES_SHA256, EXPERIMENT, MODEL, REVISION,
    load_examples, prepare, request_for, validate_record)
from sagemaker_zero_shot import request_for as zero_request


class FewShotTests(unittest.TestCase):
    def test_training_only_fixed_demonstrations_and_target_wrapper(self):
        examples = load_examples()
        self.assertEqual([e['query_index'] for e in examples], [1592, 5289, 274])
        message = request_for('SELECT 42;', examples)['messages'][0]['content']
        self.assertTrue(message.endswith('<sql>\nSELECT 42;\n</sql>'))
        self.assertNotIn('You have no tools, examples,', message)
        for i, example in enumerate(examples, 1):
            self.assertIn(f'Example {i}:', message)
            self.assertIn(example['rewritten_sql'], message)
        self.assertFalse(request_for('SELECT 42;', examples)['chat_template_kwargs']['enable_thinking'])
        self.assertNotEqual(request_for('SELECT 42;', examples), zero_request('SELECT 42;'))

    def test_frozen_population_resume_and_deduplication(self):
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            inputs, requests, receipt = prepare(run)
            self.assertEqual((len(inputs), len(requests)), (1121, 1114))
            self.assertEqual(receipt['shot_count'], 3)
            self.assertEqual(receipt['examples_sha256'], EXAMPLES_SHA256)
            self.assertEqual(prepare(run), (inputs, requests, receipt))
            (run / 'requests.jsonl').write_text('changed\n')
            with self.assertRaisesRegex(ValueError, 'Existing few-shot input changed'):
                prepare(run)

    def test_reject_zero_shot_and_changed_examples_provenance(self):
        row = {'request_key': 'key', 'input_sha256': 'sql'}
        record = {**row, 'model_id': MODEL, 'model_revision': REVISION, 'experiment': EXPERIMENT,
            'shot_count': 3, 'examples_sha256': EXAMPLES_SHA256, 'status': 'invalid_generation'}
        validate_record(row, record)
        for field, value in [('shot_count', 0), ('examples_sha256', 'other'),
                             ('experiment', 'qwen35-9b-colab-nf4-test-v1')]:
            with self.assertRaisesRegex(ValueError, 'provenance'):
                validate_record(row, {**record, field: value})


if __name__ == '__main__':
    unittest.main()
