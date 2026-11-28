"""Constants and pure helpers shared by the GRPO training, test pass and local tools.

Imports nothing platform-specific, so the local task preparation also runs on Windows.
"""
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'benchmarks'
# v2 = same training setup as v1 with the revised reward below. v1 (reward v1) produced no
# published results: its adapter was lost with the VM, so its partial test pass cannot finish.
EXPERIMENT = 'qwen35-9b-colab-nf4-grpo3-v2-test-v1'
ARTIFACT_PREFIX = 'qwen35_9b_colab_grpo3_v2'
WORK_NAME = 'colab-cli-grpo3-v2'      # local folder under benchmarks/results
SESSION = 'qwen35-grpo3-v2'           # Colab session name
# duckrl.env.score settings. v1 gave 0 to a verbatim copy of the input, which training
# collapsed into (32% of completions); v2 makes copying and no-effect edits cost something.
REWARD_VERSION = 'v2'
REWARD_SETTINGS = {
    'trivial_penalty': 0.2,          # same AST as the original (a copy): -0.2
    'same_plan_penalty': 0.05,       # a real edit that compiles to the same plan: -0.05
    'bonus_requires_benefit': True,  # +0.10 correctness bonus only with a measured benefit:
    'resource_benefit_min': 0.1,     #   speed beyond the +-10% band, or resource term >= 0.1
}
MODEL = 'Qwen/Qwen3.5-9B'
REVISION = 'c202236235762e1c871ad0ccb60c8ee5ba337b9a'
NUM_GENERATIONS = 3          # GRPO group size: candidate rewrites sampled per training prompt
TASKS_DIR = BASE / 'grpo/v1'
TASKS = TASKS_DIR / 'train_tasks.jsonl'
TASK_MANIFEST = TASKS_DIR / 'manifest.json'
TRAIN_SCHEMAS = ('tpch', 'tpcds')
MAX_SQL_TOKENS = 700         # input SQL must fit the completion budget when rewritten
MAX_COMPLETION_TOKENS = 1024
SPLIT_SEED = 'grpo-train-order-v1'


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def file_bytes(path):
    """Repository file bytes with committed line endings. A Windows checkout with
    core.autocrlf turns LF into CRLF, which changes every frozen checksum; for a tracked
    file whose committed copy is LF-only, the working copy is returned with LF endings
    (including local edits). Files committed with CRLF, such as CSVs, are left as is."""
    path = Path(path)
    data = path.read_bytes()
    if b'\r\n' not in data or len(data) > 256 << 20:
        return data
    try:
        relative = path.resolve().relative_to(ROOT).as_posix()
        indexed = subprocess.run(['git', 'show', ':' + relative], cwd=ROOT, capture_output=True,
                                 check=True).stdout
    except (ValueError, OSError, subprocess.CalledProcessError):
        return data
    return data if b'\r\n' in indexed else data.replace(b'\r\n', b'\n')


def checksum(path):
    path = Path(path)
    if path.stat().st_size <= 256 << 20:
        return hashlib.sha256(file_bytes(path)).hexdigest()
    h = hashlib.sha256()
    with open(path, 'rb') as source:
        for block in iter(lambda: source.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def read_text(path):
    return file_bytes(path).decode('utf-8')


def read_jsonl(path):
    return [json.loads(line) for line in read_text(path).splitlines() if line.strip()]


def instruction():
    """The exact zero-shot INSTRUCTION, read from blind_rewrite_pass.py without importing it
    (that module pulls in Unix-only resource accounting)."""
    tree = ast.parse(read_text(ROOT / 'scripts/blind_rewrite_pass.py'))
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'INSTRUCTION' for t in n.targets))


def prompt_content(sql):
    """Identical to the zero-shot test prompt (sagemaker_zero_shot.request_for)."""
    return instruction() + '\n<sql>\n' + sql + '\n</sql>'


_FINGERPRINT = None


def family_fingerprint(sql):
    """The split's query-family fingerprint (create_dataset_splits.group_id): comments and
    whitespace removed, unquoted identifiers lowercased, literals replaced. Loaded from that
    script's source so the algorithm cannot drift, without importing its Unix-only deps."""
    global _FINGERPRINT
    if _FINGERPRINT is None:
        tree = ast.parse(read_text(ROOT / 'scripts/create_dataset_splits.py'))
        namespace = {'re': re, 'json': json, 'hashlib': hashlib}
        nodes = [n for n in tree.body if (isinstance(n, ast.Assign) and any(
                     isinstance(t, ast.Name) and t.id == 'TOKEN' for t in n.targets)) or
                 (isinstance(n, ast.FunctionDef) and n.name in ('sha', 'group_id'))]
        if len(nodes) != 3:
            raise ValueError('Split fingerprint definition changed')
        exec(compile(ast.Module(nodes, []), 'create_dataset_splits.py', 'exec'), namespace)
        _FINGERPRINT = namespace['group_id']
    return _FINGERPRINT(sql)


def held_out_signatures(rows):
    """Query indices, exact-SQL hashes and family fingerprints of held-out rows. Rows give
    `query_index` and the SQL as `sql` or `input_sql`; fingerprints are recomputed, not
    taken from stored labels."""
    signatures = {'query_index': set(), 'sql_sha256': set(), 'family': set()}
    for row in rows:
        sql = row.get('sql', row.get('input_sql'))
        signatures['query_index'].add(int(row['query_index']))
        signatures['sql_sha256'].add(digest(sql))
        signatures['family'].add(family_fingerprint(sql))
    return signatures


def assert_no_held_out_overlap(tasks, signatures, label):
    """Refuse any training task that shares an index, exact SQL or query family with `label`."""
    overlap = [t['query_index'] for t in tasks if int(t['query_index']) in signatures['query_index'] or
               digest(t['sql']) in signatures['sql_sha256'] or family_fingerprint(t['sql']) in signatures['family']]
    if overlap:
        raise ValueError(f'{len(overlap)} training task(s) overlap {label}: {overlap[:10]}')
    return {'checked_against': label, 'held_out_rows_signatures': len(signatures['query_index']),
            'training_tasks': len(tasks), 'overlap': 0,
            'by': ['query_index', 'exact_sql_sha256', 'recomputed_family_fingerprint']}


def train_order_key(query_index):
    return digest(SPLIT_SEED + ':' + str(query_index))


_LAYER = re.compile(r'(?:^|\.)(layers\.\d+\..+)$')


def lora_targets(adapter_keys):
    """Map PEFT adapter tensors to the base module they modify.
    'base_model.model.model.layers.3.mlp.up_proj.lora_A.weight' -> 'layers.3.mlp.up_proj'."""
    modules = {}
    for key in adapter_keys:
        m = re.fullmatch(r'(.+)\.lora_([AB])(?:\.default)?\.weight', key)
        if not m:
            raise ValueError('Unexpected adapter tensor: ' + key)
        layer = _LAYER.search(m[1])
        if not layer:
            raise ValueError('Adapter module outside decoder layers: ' + key)
        modules.setdefault(layer[1], {})[m[2]] = key
    if any(set(v) != {'A', 'B'} for v in modules.values()):
        raise ValueError('Each adapted module needs both lora_A and lora_B')
    return modules


def checkpoint_key_for(module, checkpoint_keys):
    """The single checkpoint weight a LoRA module applies to. The released checkpoint
    nests the text model (for example model.language_model.layers.N...), while the
    causal-LM class used for training names it model.layers.N...; suffix matching
    bridges the two and refuses ambiguity."""
    suffix = module + '.weight'
    # Exclude the vision tower and multi-token-prediction head, which reuse layer names.
    matches = [k for k in checkpoint_keys if k.endswith('.' + suffix) and
               not any(part in ('visual', 'mtp') for part in k[:-len(suffix)].split('.'))]
    if len(matches) != 1:
        raise ValueError(f'Expected one checkpoint weight for {module}, found {matches}')
    return matches[0]
