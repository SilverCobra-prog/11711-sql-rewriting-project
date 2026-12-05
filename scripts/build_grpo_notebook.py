"""Write notebooks/qwen35_9b_grpo3_colab.ipynb with the GRPO source bundle embedded.

Run from the repository root after any change to the bundled files:  python scripts/build_grpo_notebook.py
The bundle is the one run_colab_grpo.py sends (committed line endings, fixed timestamps),
so the notebook and the CLI controller run byte-identical code.
"""
import base64
import json

from grpo_common import EXPERIMENT, ROOT
from run_colab_grpo import bundle

NOTEBOOK = ROOT / 'notebooks/qwen35_9b_grpo3_colab.ipynb'
DOC = 'https://github.com/SilverCobra-prog/11711-sql-rewriting-project/blob/main/benchmarks/QWEN35_COLAB_GRPO.md'


def cells(payload, sha):
    md = lambda text: ('markdown', text)
    code = lambda text: ('code', text)
    return [
        md(f'''# Qwen3.5-9B: GRPO training (3 rewrites per prompt), then the frozen TEST pass

Run the cells in order on **Runtime → Change runtime type → A100 GPU** (an **L4** or H100 also works
for training, e.g. a pilot; the fast kernel is built for whichever GPU you get). The test pass needs
an A100 by default, because the zero-shot run it is compared with used one. Uses Colab compute units.

1. **Train**: GRPO with LoRA, sampling **3 candidate rewrites per training prompt**. Rewards come
   from DuckDB on TPC-H/TPC-DS databases generated in this runtime.
2. **Test pass**: the trained weights rewrite the **1,121 frozen test cases** once each, with the
   original SQL plus DuckDB EXPLAIN ANALYZE, with the same vLLM generation settings.

**No test query is used in training.** Training prompts come only from the frozen pool in
`benchmarks/grpo/v1/train_tasks.jsonl` (training split only). Before training starts, the code
checks that no training prompt shares a query index, exact SQL, or query family (normalized
fingerprint) with the test set, which is exactly the zero-shot input set, and stops if any do.
The test prompts are first built after training has finished. Collect test EXPLAIN ANALYZE
inputs on the baseline Mac using `scripts/grpo_explain.py` before building this notebook
for a full run; see `benchmarks/GRPO_EXPLAIN_INPUT.md`.

Runtime/equivalence evaluation happens afterwards on the machine that measured the baselines.
[Full protocol]({DOC}).'''),
        code('''# Settings. A pilot (measure step time and memory) is MAX_STEPS = 5, TRAIN_HOURS = 0.5,
# then stop after the "Download the adapter" cell.
MAX_STEPS = 50       # optimizer updates; each uses 4 prompts x 3 sampled rewrites
TRAIN_HOURS = 2.5    # wall-clock cap; the adapter reached by then is kept
ALLOW_NON_A100_TEST_PASS = False   # True runs the test pass on an L4/H100 (GPU recorded per response)

from google.colab import drive
from pathlib import Path
import subprocess
drive.mount('/content/drive')
DRIVE = Path('/content/drive/MyDrive/sql-rewriting')   # must be under MyDrive (writable)
try:
    DRIVE.mkdir(parents=True, exist_ok=True)
    (DRIVE / '.write-test').write_text('ok'); (DRIVE / '.write-test').unlink()
except OSError as error:
    raise RuntimeError(f'Cannot write to {DRIVE}. Use a folder under /content/drive/MyDrive; '
                       '"Shared with me" is read-only here (add a shortcut to My Drive instead).') from error
DRIVE_RUN_DIR = str(DRIVE / ''' + repr(EXPERIMENT) + ''')                  # persistent run records
TRAIN_DIR = str(DRIVE / ''' + repr(EXPERIMENT + '-train') + ''')            # checkpoints + adapter
RUN_DIR = '/content/' + ''' + repr(EXPERIMENT) + '''                          # local working copy
NOTEBOOK = True
subprocess.run(['nvidia-smi'], check=True)'''),
        code(f'''# Embedded source bundle (same bytes the CLI controller sends). No GitHub login needed.
import base64, hashlib, io, zipfile
REPO = Path('/content/11711-sql-rewriting-project')
PAYLOAD = {payload!r}
BUNDLE_SHA256 = {sha!r}
raw = base64.b64decode(PAYLOAD)
assert hashlib.sha256(raw).hexdigest() == BUNDLE_SHA256, 'Embedded source checksum differs'
REPO.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(io.BytesIO(raw)) as archive:
    for name in archive.namelist():
        assert (REPO / name).resolve().is_relative_to(REPO), 'Unsafe archive path'
    archive.extractall(REPO)
exec(compile((REPO / 'scripts/colab_grpo_bootstrap.py').read_text(), 'colab_grpo_bootstrap.py', 'exec'))
restore()   # brings back run records saved on Drive by an earlier session
print('Verified embedded source bundle:', BUNDLE_SHA256)'''),
        md('''## 1. Install the pinned environment
About 15–25 minutes: vLLM/PyTorch/Transformers pins of the earlier runs plus TRL 1.18.2 and
PEFT 0.21.3 in a separate virtualenv, then the fast-kernel build for this GPU and its numerical check.
No runtime restart is needed. Rerun this cell (and the two above) in every new session.'''),
        code('install()'),
        md('''## 2. GRPO training
Builds the DuckDB databases, checks the training pool against the test set, then trains.
Checkpoints go to Drive every 10 updates; after a disconnect, rerun the cells above and this one
to resume from the newest checkpoint (the wall-clock cap restarts with the session).'''),
        code('''autosync(300)   # copies run records to Drive every 5 minutes
train(MAX_STEPS, TRAIN_HOURS)
package_adapter()
sync()
import json
receipt = json.loads((Path(RUN_DIR) / 'grpo_training.json').read_text())
print({k: receipt[k] for k in ('optimizer_steps', 'train_seconds', 'stopped_by_wall_clock', 'adapter_sha256')})
print('Test-set leakage check:', receipt['test_set_leakage_check'])'''),
        md('''## Download the adapter and training logs
The LoRA adapter, training receipt, per-step logs and reward outcomes (a few hundred MB at most).
**For a pilot, stop here** and disconnect the runtime to stop using compute units.'''),
        code('''import shutil
from google.colab import files
shutil.copy('/content/grpo-adapter.zip', DRIVE_RUN_DIR + '-adapter.zip')
files.download('/content/grpo-adapter.zip')'''),
        md('''## 3. Test pass
Merges the adapter into the released checkpoint layout, then rewrites the 1,121 frozen test cases
(1,114 unique prompts) with the unchanged vLLM NF4 setup: greedy, one attempt per prompt, no repair.
Saved responses are copied to Drive every 5 minutes; after a disconnect, rerun the setup cells
and this one to continue where it stopped. Expect a few hours.'''),
        code('''autosync(300)
test_pass()
sync()'''),
        md('''## 4. Export for local evaluation
Download the ZIP and unzip it. On the machine that measured the baselines, run the import and
benchmark commands from the protocol document with `--source` pointing at the unzipped folder.
Also works for a partial run; the files stay on Drive if the download is interrupted.'''),
        code('''sync()
archive = shutil.make_archive('/content/' + ''' + repr(EXPERIMENT) + ''', 'zip', DRIVE_RUN_DIR)
files.download(archive)'''),
    ]


def main():
    raw, sha = bundle()
    notebook = {'nbformat': 4, 'nbformat_minor': 5, 'metadata': {
        'accelerator': 'GPU', 'colab': {'name': NOTEBOOK.name, 'gpuType': 'A100'},
        'kernelspec': {'name': 'python3', 'display_name': 'Python 3'}}, 'cells': []}
    for i, (kind, text) in enumerate(cells(base64.b64encode(raw).decode(), sha)):
        cell = {'cell_type': kind, 'id': f'grpo3-{i}', 'metadata': {}, 'source': text.splitlines(keepends=True)}
        if kind == 'code':
            cell.update(execution_count=None, outputs=[])
        notebook['cells'].append(cell)
    NOTEBOOK.parent.mkdir(exist_ok=True)
    NOTEBOOK.write_text(json.dumps(notebook, indent=1) + '\n', encoding='utf-8', newline='\n')
    print(f'Wrote {NOTEBOOK.relative_to(ROOT)}: {len(raw)} compressed bytes, bundle SHA256 {sha}')


if __name__ == '__main__':
    main()
