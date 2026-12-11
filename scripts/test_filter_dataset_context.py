import json
from pathlib import Path
import tempfile
import unittest

from deduplicate_dataset_splits import BASE, SPLITS, checksum, read_rows
from filter_dataset_context import PROMPT_LIMIT, PromptCounter, build, filter_rows


class ContextFilterTests(unittest.TestCase):
    def test_boundary_and_test_preservation(self):
        partitions = {s: [dict(query_index=i, query_id=str(i), dataset='duckdb', split=s,
                               input_sha256='test', sql=str(n))
                          for i, n in enumerate((PROMPT_LIMIT - 1, PROMPT_LIMIT, PROMPT_LIMIT + 1))]
                      for s in SPLITS}
        kept, removed, audit = filter_rows(partitions, int)
        for split in ('train', 'validation'):
            self.assertEqual([r['sql'] for r in kept[split]], [str(PROMPT_LIMIT - 1), str(PROMPT_LIMIT)])
        for split in ('id_test', 'ood_test'):
            self.assertEqual(kept[split], partitions[split])
        self.assertEqual(len(removed), 2)
        self.assertEqual(len(audit), 6)

    def test_exact_template_for_sql_prompt(self):
        counter = PromptCounter(BASE / 'results/qwen35-9b-zero-shot-test-v1/tokenizer.json',
                                BASE / 'splits/v3/chat_template.jinja')
        content = counter.instruction + '\n<sql>\nSELECT 1;\n</sql>'
        self.assertEqual(counter.render('SELECT 1;'),
                         '<|im_start|>user\n' + content + '<|im_end|>\n'
                         '<|im_start|>assistant\n<think>\n\n</think>\n\n')

    def test_frozen_manifests_reproduce_and_cover_retained_queries(self):
        source, target = BASE / 'splits/v2', BASE / 'splits/v3'
        with tempfile.TemporaryDirectory() as directory:
            generated = Path(directory)
            summary = build(source, generated,
                            BASE / 'results/qwen35-9b-zero-shot-test-v1/tokenizer.json',
                            target / 'chat_template.jinja')
            self.assertEqual(summary['totals'], dict(train=4176, validation=532, id_test=525, ood_test=571))
            self.assertEqual(summary['removed_for_context_total'], 16)
            for path in generated.iterdir():
                self.assertEqual(path.read_bytes(), (target / path.name).read_bytes())
        for name, expected in summary['manifest_sha256'].items():
            self.assertEqual(checksum(target / name), expected)
        selected = set()
        for split in SPLITS:
            rows = read_rows(target / (split + '.jsonl'))
            original = {r['query_index']: r for r in read_rows(source / (split + '.jsonl'))}
            self.assertEqual([r['query_index'] for r in rows],
                             json.loads((target / (split + '.indices.json')).read_text()))
            for row in rows:
                self.assertEqual(row, original[row['query_index']])
                selected.add(row['query_index'])
        for prefix in ('id_test', 'ood_test', 'test'):
            for extension in ('.jsonl', '.indices.json'):
                self.assertEqual((target / (prefix + extension)).read_bytes(),
                                 (source / (prefix + extension)).read_bytes())
        self.assertEqual({r['query_index'] for r in read_rows(target / 'execution_tasks.jsonl')}, selected)
        audit = read_rows(target / 'prompt_token_counts.jsonl')
        self.assertEqual(len(audit), 4190 + 534)
        for row in audit:
            self.assertEqual(row['retained'], row['query_index'] in selected)
            self.assertEqual(row['retained'], row['prompt_tokens'] <= PROMPT_LIMIT)
        self.assertIn(409, {r['query_index'] for r in read_rows(target / 'removed_for_context.jsonl')})


if __name__ == '__main__':
    unittest.main()
