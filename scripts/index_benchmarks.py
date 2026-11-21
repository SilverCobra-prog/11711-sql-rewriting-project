#!/usr/bin/env python3
"""Build the query catalog offline, preserving raw upstream sources."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'benchmarks'
LOCK = json.loads((BASE / 'sources.lock.json').read_text())
BY_SOURCE = {x['source_path']: x for x in LOCK['files'] if x['dataset'] in ('duckdb', 'tpch', 'tpcds')}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, text):
    target = BASE / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text.rstrip() + '\n')
    return path


def record(item, identifier, path=None, **extra):
    path = path or item['path']
    data = (BASE / path).read_bytes()
    assert data.strip(), path
    return dict(dataset=item['dataset'], id=identifier, kind='query', path=path,
                sha256=sha(data), source_url=item['url'], source_path=item['path'],
                data_directory=item['dataset'] + '/data',
                validation='not_executed', **extra)


def expand_benchmark(item):
    text = (BASE / item['path']).read_text()
    # DuckDB template variables are simple literal ${NAME} substitutions.
    for _ in range(8):
        match = re.search(r'^template (\S+)\s*$', text, re.M)
        if not match:
            return text
        template = BY_SOURCE.get(match[1])
        if template is None:
            raise ValueError(f'Missing benchmark template: {match[1]}')
        variables = dict(re.findall(r'^([A-Za-z_][A-Za-z_0-9]*)=(.*)$', text, re.M))
        variables['FILE_PATH'] = item['source_path']
        text = (BASE / template['path']).read_text()
        for key, value in variables.items():
            text = text.replace('${' + key + '}', value)
    raise ValueError('Recursive benchmark template')


def duckdb_query(item):
    text = expand_benchmark(item)
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line == 'run':
            block = []
            for next_line in lines[i + 1:]:
                if not next_line.strip():
                    break
                block.append(next_line)
            sql = '\n'.join(block)
            if '${' in sql:
                return None, 'unresolved_variables'
            return sql, None
        if line.startswith('run '):
            source = BY_SOURCE.get(line[4:].strip())
            if source is None:
                return None, 'external_run_file'
            return (BASE / source['path']).read_text(), None
    return None, 'no_sql_run'


def main():
    records = []
    skipped = []
    duckdb_candidates = []
    for item in LOCK['files']:
        name, kind, path = item['dataset'], item['kind'], item['path']
        if kind == 'query':
            schema = path.split('/')[2] if name == 'sqlstorm' else name
            dialect = 'duckdb' if name in ('tpch', 'tpcds') else 'postgresql' if name == 'job' else 'multi_engine'
            records.append(record(item, str(Path(path).relative_to(name).with_suffix('')), schema=schema, dialect=dialect))
        elif kind == 'template':
            entry = record(item, '/'.join(Path(path).parts[-2:]), schema='dsb', dialect='postgresql')
            entry['kind'] = 'template'
            entry['requires_parameter_generation'] = True
            records.append(entry)
        elif name == 'musicbrainz' and kind == 'user_query':
            dialect = 'duckdb' if '.duckdb.' in path else 'sqlite'
            records.append(record(item, 'spring2026/' + Path(path).stem,
                                  schema='musicbrainz_spring2026', dialect=dialect,
                                  authority='user_submission',
                                  data_path='musicbrainz/data/musicbrainz-cmudb2026.db'))
        elif kind == 'pairs':
            pairs = [json.loads(line) for line in (BASE / path).read_text().splitlines() if line.strip()]
            assert len(pairs) == 300, len(pairs)
            assert len({x['id'] for x in pairs}) == 300
            for pair in pairs:
                identifier = str(pair['id']).zfill(3)
                slow = save(f'effi_sql/queries/{identifier}.sql', pair['base_sql'])
                fast = save(f'effi_sql/references/{identifier}.sql', pair['optimized_sql'])
                records.append(record(item, identifier, slow, schema=pair['db'], dialect='postgresql',
                                      reference_path=fast, reference_sha256=sha((BASE / fast).read_bytes()),
                                      upstream_id=pair['id']))
        elif kind == 'definition':
            sql, reason = duckdb_query(item)
            if reason or not sql.strip():
                skipped.append({'path':path, 'reason':reason or 'empty_run'})
                continue
            # The evaluation subset contains read-oriented workloads. Preserve other
            # definitions upstream but do not pass writes or harness commands as SQL.
            uncommented = re.sub(r'/\*.*?\*/|--[^\n]*', '', sql, flags=re.S).lstrip()
            if not re.match(r'(SELECT|WITH|FROM|SUMMARIZE|EXPLAIN|PIVOT)\b', uncommented, re.I):
                skipped.append({'path':path, 'reason':'non_read_query'})
                continue
            duckdb_candidates.append((item, sql))
    # Reproducible 500-case subset, ranked by source path hash; no random state.
    duckdb_candidates.sort(key=lambda pair:sha(pair[0]['source_path'].encode()))
    assert len(duckdb_candidates) >= 500, len(duckdb_candidates)
    for item, sql in duckdb_candidates[:500]:
        relative = str(Path(item['source_path']).relative_to('benchmark').with_suffix('.sql'))
        path = save('duckdb/queries/' + relative, sql)
        records.append(record(item, relative[:-4], path, schema='duckdb_benchmark', dialect='duckdb',
                              requires_benchmark_setup=True))
    records.sort(key=lambda r:(r['dataset'],r['id']))
    assert len({(r['dataset'],r['id']) for r in records}) == len(records)
    # Assign the original execution indices before excluding archived datasets.
    # References occupy their own slots; remaining queries keep historical IDs.
    index=1
    for row in records:
        row['query_index']=index;index+=1
        if row.get('reference_path'):
            row['reference_query_index']=index;index+=1
    exclusions=json.loads((BASE/'query_exclusions.json').read_text())['queries']
    exclusions={r['query_index']:r for r in exclusions}
    excluded=[];active=[]
    for row in records:
        rule=exclusions.get(row['query_index'])
        if rule:
            assert all(rule[key]==row[key] for key in ('dataset','id','sha256')),row['query_index']
            excluded.append({**row,'exclusion_reason':rule['reason']})
        elif row['dataset']=='musicbrainz':excluded.append({**row,'exclusion_reason':'removed_by_user'})
        else:active.append(row)
    assert set(exclusions)<={r['query_index'] for r in excluded}
    records=active
    (BASE/'catalog.excluded.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in excluded))
    counts = Counter(r['dataset'] for r in records)
    for name, count in dict(tpch=22,tpcds=99,job=113,dsb=37,sqlstorm=4998,effi_sql=300,duckdb=500).items():
        assert counts[name] == count, (name,counts[name])
    (BASE / 'catalog.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in records))
    summary = {'counts':dict(sorted(counts.items())), 'total_entries':len(records),
               'excluded_counts':dict(Counter(r['dataset'] for r in excluded)),
               'unique_exact_query_texts':len({r['sha256'] for r in records if r['kind']=='query'}),
               'duckdb':{'definitions':sum(x['kind']=='definition' for x in LOCK['files']),
                         'eligible_read_workloads':len(duckdb_candidates),'selected':500,
                         'selection':'Lowest SHA-256(source_path), without deduplication.',
                         'skipped':skipped},
               'validation':'Counts, source checksums and extraction only; queries have not been executed.'}
    (BASE / 'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps(summary['counts'],indent=2))


if __name__ == '__main__':
    main()
