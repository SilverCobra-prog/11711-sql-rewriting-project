"""Checks for recorded compatibility edits, source guards, and SQL semantics."""
import unittest
from pathlib import Path

import duckdb
from duckdb_compat import BASE, compatibility_map, compatible_sql


class CompatibilityTests(unittest.TestCase):
    def test_all_edits_match_and_parse(self):
        with duckdb.connect() as con:
            for path in compatibility_map():
                with self.subTest(path=path):
                    sql=(BASE/path).read_text()
                    adapted,notes=compatible_sql(sql,path)
                    self.assertNotEqual(adapted,sql)
                    self.assertTrue(notes)
                    self.assertTrue(con.extract_statements(adapted))

    def test_changed_source_requires_review(self):
        path=next(iter(compatibility_map()))
        with self.assertRaisesRegex(ValueError,'Compatibility source changed'):
            compatible_sql((BASE/path).read_text()+'\n',path)

    def test_bind_all_adapted_queries_when_local_data_exists(self):
        from execute_all_queries import jobs
        tasks={t['executed_path']:t for t in jobs(include_excluded=True)}
        databases={tasks[path]['database'] for path in compatibility_map()}
        if any(not Path(path).is_file() for path in databases):
            self.skipTest('Native benchmark databases are not prepared')
        connections={}
        try:
            for path in compatibility_map():
                with self.subTest(path=path):
                    database=tasks[path]['database']
                    if database not in connections:connections[database]=duckdb.connect(database,read_only=True)
                    sql,_=compatible_sql((BASE/path).read_text(),path)
                    connections[database].execute('EXPLAIN '+sql).fetchall()
        finally:
            for con in connections.values():con.close()

    def test_unlisted_queries_are_untouched(self):
        sql="SELECT 'at.title', 'to_char(d, format)' AS example -- at.x\n"
        self.assertEqual(compatible_sql(sql,'custom.sql'),(sql,[]))

    def test_active_set_keeps_dsb_and_preserves_indices(self):
        import csv
        import sys
        from execute_all_queries import jobs
        csv.field_size_limit(sys.maxsize)
        with (BASE/'execution_results.csv').open(newline='') as source:
            historical={(r['dataset'],r['query_id'],r['role']):int(r['query_index']) for r in csv.DictReader(source)}
        active=jobs()
        self.assertEqual(len(active),6369)
        self.assertFalse({1683,3571}&{t['query_index'] for t in active})
        import json
        excluded=[json.loads(line) for line in (BASE/'catalog.excluded.jsonl').read_text().splitlines()]
        self.assertEqual({r['query_index'] for r in excluded if r.get('exclusion_reason')=='too_long'},{1683,3571})
        self.assertFalse(any(t['dataset']=='musicbrainz' for t in active))
        self.assertEqual(sum(t['dataset']=='dsb' for t in active),37)
        for task in active:
            self.assertEqual(task['query_index'],historical[task['dataset'],task['query_id'],task['role']])
        self.assertEqual(len(jobs(include_excluded=True)),6384)

    def test_positive_join_membership_preserves_null_matching(self):
        with duckdb.connect() as con:
            rows=con.execute("""
                WITH arrays(items) AS (VALUES ([1,2]), ([NULL,1]), ([]::INTEGER[]), (NULL::INTEGER[])),
                     vals(value) AS (VALUES (1), (3), (NULL))
                SELECT (value = ANY(items)) IS TRUE,
                       list_contains(items,value) IS TRUE FROM arrays, vals
            """).fetchall()
            self.assertTrue(all(before==after for before,after in rows))

    def test_review_date_key_is_numeric(self):
        path='dsb/queries/sf1-seed997/query030.sql'
        adapted,_=compatible_sql((BASE/path).read_text(),path)
        self.assertIn('CAST(c_last_review_date AS INTEGER) AS c_last_review_date_sk',adapted)


if __name__=='__main__':unittest.main()
