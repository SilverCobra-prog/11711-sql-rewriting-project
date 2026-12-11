import json
from pathlib import Path
import tempfile
import unittest

from deduplicate_dataset_splits import BASE, SPLITS, build, checksum, deduplicate, read_rows


class DeduplicationTests(unittest.TestCase):
    def row(self, index, family, dataset='sqlstorm', split='train'):
        return dict(query_index=index, leakage_group=family, dataset=dataset,
                    split=split, query_id=str(index), input_sha256='example')

    def test_keep_lowest_index_across_both_sources_and_remove_external_overlap(self):
        partitions = {s: [] for s in SPLITS}
        partitions['train'] = [self.row(3, 'a'), self.row(2, 'a', 'duckdb'), self.row(1, 'external')]
        external = [dict(leakage_group='external', dataset='tpch', query_index=99)]
        result, removed = deduplicate(partitions, external)
        self.assertEqual([r['query_index'] for r in result['train']], [2])
        self.assertEqual(removed[0]['reason'], 'overlap_with_other_dataset')
        self.assertEqual(removed[0]['matches'], external)
        self.assertEqual(removed[1]['retained_query_index'], 2)

    def test_reject_cross_split_families(self):
        partitions = {s: [] for s in SPLITS}
        partitions['train'] = [self.row(1, 'a')]
        partitions['id_test'] = [self.row(2, 'a', split='id_test')]
        with self.assertRaisesRegex(ValueError, 'Cross-split'):
            deduplicate(partitions)

    def test_frozen_v2_is_reproducible_and_complete(self):
        source = BASE / 'splits/v1'
        target = BASE / 'splits/v2'
        with tempfile.TemporaryDirectory() as directory:
            generated = Path(directory)
            summary = build(source, generated)
            self.assertEqual(summary['totals'], dict(train=4190, validation=534, id_test=525, ood_test=571))
            self.assertEqual(summary['removed_total'], 251)
            for path in generated.iterdir():
                self.assertEqual(path.read_bytes(), (target / path.name).read_bytes())
            for name, expected in summary['manifest_sha256'].items():
                self.assertEqual(checksum(target / name), expected)
        external = {r['leakage_group'] for r in read_rows(target / 'other_dataset_families.jsonl')}
        retained = {}
        families = set()
        for split in SPLITS:
            rows = read_rows(target / (split + '.jsonl'))
            self.assertEqual([r['query_index'] for r in rows], json.loads((target / (split + '.indices.json')).read_text()))
            original = {r['query_index']: r for r in read_rows(source / (split + '.jsonl'))}
            for row in rows:
                self.assertEqual(row, original[row['query_index']])
                retained[row['query_index']] = row
                if row['dataset'] in ('sqlstorm', 'duckdb'):
                    self.assertNotIn(row['leakage_group'], families)
                    self.assertNotIn(row['leakage_group'], external)
                    families.add(row['leakage_group'])
        for removed in read_rows(target / 'removed_duplicates.jsonl'):
            representative = retained[removed['retained_query_index']]
            self.assertEqual(removed['leakage_group'], representative['leakage_group'])
            self.assertEqual(removed['split'], representative['split'])
        self.assertEqual((target / 'ood_test.jsonl').read_bytes(), (source / 'ood_test.jsonl').read_bytes())
        self.assertEqual({r['query_index'] for r in read_rows(target / 'execution_tasks.jsonl')}, set(retained))
        self.assertEqual(read_rows(target / 'test.jsonl'), sorted(
            read_rows(target / 'id_test.jsonl') + read_rows(target / 'ood_test.jsonl'), key=lambda r: r['query_index']))


if __name__ == '__main__':
    unittest.main()
