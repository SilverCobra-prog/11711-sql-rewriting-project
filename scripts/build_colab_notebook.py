"""Embed the minimal test-only source bundle so Colab needs no GitHub credentials."""
import base64
import hashlib
import io
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    split = ROOT / 'benchmarks/splits/v1'
    tests = [json.loads(line) for line in (split / 'test.jsonl').read_text().splitlines()]
    paths = {Path('scripts') / name for name in (
        'colab_zero_shot.py', 'sagemaker_zero_shot.py', 'benchmark_duckdb.py',
        'blind_rewrite_pass.py', 'duckdb_compat.py', 'execute_all_queries.py', 'query_diagnostics.py')}
    paths.update(Path('benchmarks/splits/v1') / name for name in ('test.jsonl', 'summary.json', 'execution_tasks.jsonl'))
    paths.update(Path('benchmarks') / row['source_path'] for row in tests)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for relative in sorted(paths):
            path = (ROOT / relative).resolve()
            if not path.is_relative_to(ROOT): raise ValueError('Source escapes repository')
            info = zipfile.ZipInfo(relative.as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    raw = stream.getvalue()
    encoded = base64.b64encode(raw).decode()
    sha = hashlib.sha256(raw).hexdigest()
    path = ROOT / 'notebooks/qwen35_9b_zero_shot_colab.ipynb'
    notebook = json.loads(path.read_text())
    cell = next(c for c in notebook['cells'] if c.get('id') == 'qwen35-3')
    source = f'''# Embedded test-only source bundle. No GitHub login or database download needed.
import base64, hashlib, io, zipfile
REPO = Path('/content/11711-sql-rewriting-project')
PAYLOAD = {encoded!r}
raw = base64.b64decode(PAYLOAD)
assert hashlib.sha256(raw).hexdigest() == {sha!r}, 'Embedded source checksum differs'
REPO.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(io.BytesIO(raw)) as archive:
    for name in archive.namelist():
        assert (REPO / name).resolve().is_relative_to(REPO), 'Unsafe archive path'
    archive.extractall(REPO)
SCRIPT = REPO / 'scripts/colab_zero_shot.py'
print('Verified embedded test-only source bundle:', {sha!r})
'''
    cell['source'] = source.splitlines(keepends=True)
    path.write_text(json.dumps(notebook, indent=2) + '\n')
    print(f'Embedded {len(paths)} files, {len(raw)} compressed bytes; SHA256 {sha}')


if __name__ == '__main__': main()
