import json
import ast
from pathlib import Path
import re
import tempfile
import unittest

from colab_few_shot import (EXAMPLES_SHA256, EXPERIMENT, MODEL, REVISION,
    load_examples, prepare, request_for, validate_record)
from sagemaker_zero_shot import request_for as zero_request


class FewShotTests(unittest.TestCase):
    def test_snapshot_recognizes_few_shot_worker_before_applying_inactivity_cleanup(self):
        tree = ast.parse(Path(__file__).with_name('monitor_colab_a100.py').read_text())
        source = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == 'SNAPSHOT' for t in n.targets))
        snapshot = ast.parse(source)
        call = next(n for n in ast.walk(snapshot) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == 'run')
        pattern = ast.literal_eval(call.args[0])[2]
        prefix = '/content/qwen-vllm-env/bin/python -u /content/11711-sql-rewriting-project/scripts/'
        for command in ['colab_vllm_zero_shot.py --work-dir /content/run --concurrency 4',
                        'colab_vllm_zero_shot.py --few-shot --work-dir /content/run --concurrency 4']:
            self.assertIsNotNone(re.search(pattern, prefix + command))
        self.assertIsNone(re.search(pattern, prefix + 'unrelated.py'))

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
