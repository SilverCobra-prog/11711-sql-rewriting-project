import hashlib
import json
from pathlib import Path
import unittest

from create_dataset_splits import BASE,group_id,partition,TARGETS,OOD


class SplitTests(unittest.TestCase):
    def test_grouping_keeps_comment_case_and_literal_variants_together(self):
        self.assertEqual(group_id("SELECT x FROM t WHERE y=1 AND z='one'"),
                         group_id("-- note\nselect X from T where Y=20 and Z='two';".rstrip(';')))
        self.assertNotEqual(group_id('SELECT x FROM t'),group_id('SELECT y FROM t'))

    def test_whole_families_are_assigned_to_exact_sized_partitions(self):
        rows=[{'query_index':i,'leakage_group':f'g{i//2}'} for i in range(20)]
        split=partition(rows,{'train':12,'validation':4,'id_test':4})
        self.assertEqual({k:len(v) for k,v in split.items()},{'train':12,'validation':4,'id_test':4})
        groups=[{r['leakage_group'] for r in split[k]} for k in ('train','validation','id_test')]
        self.assertTrue(all(not groups[i]&groups[j] for i in range(3) for j in range(i)))

    def test_frozen_manifests_have_requested_counts_and_no_cross_split_families(self):
        root=BASE/'splits/v1';summary=json.loads((root/'summary.json').read_text())
        seen=set();families={};all_rows=[]
        for split,total in [('train',4400),('validation',550),('id_test',550),('ood_test',571)]:
            rows=[json.loads(l) for l in (root/(split+'.jsonl')).read_text().splitlines()]
            self.assertEqual(len(rows),total)
            for row in rows:
                self.assertNotIn(row['query_index'],seen);seen.add(row['query_index'])
                self.assertNotIn(row['query_index'],(1683,3571));self.assertNotEqual(row['dataset'],'musicbrainz')
                self.assertEqual(row['role'],'original')
                previous=families.setdefault(row['leakage_group'],split);self.assertEqual(previous,split)
                self.assertEqual(hashlib.sha256(row['sql'].encode()).hexdigest(),row['input_sha256'])
                self.assertEqual(hashlib.sha256((BASE/row['source_path']).read_bytes()).hexdigest(),row['source_sha256'])
            all_rows+=rows
        test=[json.loads(l) for l in (root/'test.jsonl').read_text().splitlines()]
        self.assertEqual({r['query_index'] for r in test},{r['query_index'] for r in all_rows if r['split'].endswith('test')})
        self.assertEqual(len(test),1121)
        for filename,expected in summary['manifest_sha256'].items():
            self.assertEqual(hashlib.sha256((root/filename).read_bytes()).hexdigest(),expected)
        self.assertEqual(hashlib.sha256((BASE/'catalog.jsonl').read_bytes()).hexdigest(),summary['source_catalog_sha256'])


if __name__=='__main__':unittest.main()
