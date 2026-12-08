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
    # Single-turn GRPO from the base model on 200 v7 golden TPC-H/TPC-DS queries
    # (scripts/ministral_grpo.py); only the penalty for an unchanged AST or plan differs.
    'rl_pen05': {'train': None, 'grpo_penalty': 0.5, 'eval': ['golden_val100']},
    'rl_pen1': {'train': None, 'grpo_penalty': 1.0, 'eval': ['golden_val100']},
    'rl_pen2': {'train': None, 'grpo_penalty': 2.0, 'eval': ['golden_val100']},
    # Teammate's final iterative-GRPO adapter (checkpoint 185, base + fresh LoRA), scored single-turn
    # with the SFT prompt like base/sft; id_test35 = the 35 untrained golden-tail queries (split v8).
    'rl185': {'train': None, 'adapter': 'rl185', 'eval': ['test271', 'id_test35']},
    'id_base': {'train': None, 'eval': ['id_test35']},
    'id_sftall': {'train': None, 'adapter': 'sftall', 'eval': ['id_test35']},
    # The same RL adapter (and the base model) in the multi-turn tool loop it was trained in, on validation:
    # scripts/ministral_toolloop_eval.py replays TRL's rollout greedily with the training environment.
    'tl_rl185': {'train': None, 'adapter': 'rl185', 'toolloop': True, 'eval': ['golden_val100']},
    'tl_base': {'train': None, 'toolloop': True, 'eval': ['golden_val100']},
    # Reward-penalty sweep: the iterative (multi-turn tool) GRPO of scripts/train_iterative_grpo.py,
    # with the tool-call replay fixed, from the base model with a fresh LoRA on the same 100 v8 golden
    # training queries (RL_QUERY_SET). Only the reward for a submission with the same SQL AST or DuckDB
    # plan differs (-0.5, -1, -2). Each adapter is then scored single-turn, like rl185 and sft.
    'rl100_pen05': {'train': None, 'iterative_penalty': 0.5, 'eval': ['golden_val100', 'test271', 'id_test35']},
    'rl100_pen1': {'train': None, 'iterative_penalty': 1.0, 'eval': ['golden_val100', 'test271', 'id_test35']},
    'rl100_pen2': {'train': None, 'iterative_penalty': 2.0, 'eval': ['golden_val100', 'test271', 'id_test35']},
}
RL_QUERY_SET = 'benchmarks/rl/v8_golden100_seed11711.jsonl'   # relative to ROOT
RL_TRAIN_HOURS = 20.0   # training stops at an optimizer step after this, inside Colab's 24 h session limit
GRPO_TASKS = 'grpo_train_tpc_golden.jsonl'
EVAL_FILES = {'test271': 'eval_test271.jsonl', 'effi_all': 'eval_effi_all.jsonl',
              'effi_heldout150': 'eval_effi_heldout150.jsonl', 'golden_val100': 'eval_golden_val100.jsonl',
              'id_test35': 'eval_id_test35.jsonl'}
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
