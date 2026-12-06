"""Shared settings for the Ministral 3 14B Effi-SQL SFT experiments.

Used locally (data build, controller, evaluation) and on the Colab VM (training and
generation), so it imports only the standard library.

Experiments (all served and decoded identically: greedy, at most 8,192 new tokens):
  base    no training; the control, run through the same vLLM path as the SFT models
  sft150  QLoRA SFT on 150 Effi-SQL (original -> DuckDB-verified reference) pairs
  sftall  QLoRA SFT on every Effi-SQL pair with a DuckDB-verified target (244 of 300)

Evaluation: the 271 OOD test queries outside Effi-SQL (JOB, TPC-DS, TPC-H, DSB) for
every experiment, plus Effi-SQL queries a model was not trained on (all 300 for
base, the other 150 for sft150).

Validation (val_*): base and the two already-trained adapters (uploaded to the VM, not
retrained) on 100 held-out golden queries (split v7 validation), to choose an adapter without using the test set.
"""
import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = 'mistralai/Ministral-3-14B-Instruct-2512-BF16'
REVISION = 'e4cc03482199411cf0051723b3303e2c6a93c8b6'
# The repository also ships consolidated.safetensors (the same weights in Mistral's
# own format) and params.json; the HF-format shards are enough for training and vLLM.
DOWNLOAD_IGNORE = ['consolidated.safetensors', 'params.json']
MAX_NEW_TOKENS = 8192          # as in the Bedrock zero-shot pass (temperature 0)
MAX_MODEL_LEN = 12288          # longest test prompt is 3,598 tokens
DATA_DIR = ROOT / 'benchmarks/sft/ministral_effi'
EXPERIMENTS = {
    'base': {'train': None, 'eval': ['test271', 'effi_all']},
    'sft150': {'train': 'train_effi150.jsonl', 'eval': ['test271', 'effi_heldout150']},
    'sftall': {'train': 'train_effi_all.jsonl', 'eval': ['test271']},
    # 'adapter': reuse the adapter trained by that experiment (uploaded by the controller).
    'val_base': {'train': None, 'eval': ['golden_val100']},
    'val_sft150': {'train': None, 'adapter': 'sft150', 'eval': ['golden_val100']},
    'val_sftall': {'train': None, 'adapter': 'sftall', 'eval': ['golden_val100']},
}
EVAL_FILES = {'test271': 'eval_test271.jsonl', 'effi_all': 'eval_effi_all.jsonl',
              'effi_heldout150': 'eval_effi_heldout150.jsonl', 'golden_val100': 'eval_golden_val100.jsonl'}
TRAINING = {
    'method': 'qlora', 'quant_type': 'nf4', 'double_quant': True, 'compute_dtype': 'bfloat16',
    'lora_r': 16, 'lora_alpha': 32, 'lora_dropout': 0.05,
    'lora_target': r'.*language_model.*\.(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)$',
    'epochs': 3, 'learning_rate': 1e-4, 'batch_size': 1, 'gradient_accumulation': 8,
    'warmup_ratio': 0.05, 'weight_decay': 0.0, 'max_grad_norm': 1.0, 'seed': 11711,
    'max_seq_len': 4096,
}


def instruction():
    """The exact zero-shot INSTRUCTION from blind_rewrite_pass.py, read without importing it."""
    tree = ast.parse((ROOT / 'scripts/blind_rewrite_pass.py').read_text(encoding='utf-8'))
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'INSTRUCTION' for t in n.targets))


def user_message(sql):
    """The zero-shot user turn, exactly as Bedrock received it."""
    return instruction() + '\n<sql>\n' + sql + '\n</sql>'


def prompt_text(sql):
    """Mistral instruct format with no system prompt. The model's HF chat template would
    insert a long default system prompt containing today's date; the Bedrock zero-shot
    request had none, so neither do training or generation here."""
    return '<s>[INST]' + user_message(sql) + '[/INST]'


def completion_text(sql):
    return sql + '</s>'


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open('w', encoding='utf-8', newline='\n') as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
