"""Apply explicit, checksum-guarded DuckDB compatibility edits to collected SQL."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

BASE=Path(__file__).resolve().parents[1]/'benchmarks'
MANIFEST=BASE/'duckdb_compatibility.json'


@lru_cache(maxsize=1)
def compatibility_map():
    return json.loads(MANIFEST.read_text())


def compatible_sql(sql,path):
    path=Path(path)
    if path.is_absolute():
        try:path=path.relative_to(BASE)
        except ValueError:return sql,[]
    entry=compatibility_map().get(path.as_posix())
    if entry is None:return sql,[]
    if hashlib.sha256(sql.encode()).hexdigest()!=entry['source_sha256']:
        raise ValueError(f'Compatibility source changed: {path}; review the edits before running')
    for edit in reversed(entry['edits']):
        start=edit['start'];end=start+len(edit['before'])
        if sql[start:end]!=edit['before']:raise ValueError(f'Invalid compatibility edit: {path}:{start}')
        sql=sql[:start]+edit['after']+sql[end:]
    return sql,entry['notes']
