---
name: ministral-sft-models
description: Download the Ministral 3 14B Effi-SQL SFT LoRA adapters (sft150, sftall) from the project's private S3 bucket, verify them, and load or merge them onto the base model, e.g. as the starting policy for RL/GRPO. Use when asked to get, fetch, load or start from the SFT model, the SFT-ed Ministral, or the Effi-SQL adapters.
---

# Get the Ministral Effi-SQL SFT models from S3

The SFT models are **PEFT LoRA adapters** (r=16, alpha=32; trained with QLoRA, i.e.
on an NF4-quantized base) for the base checkpoint
`mistralai/Ministral-3-14B-Instruct-2512-BF16` at revision
`e4cc03482199411cf0051723b3303e2c6a93c8b6`. They are not full models: load the
base, then the adapter. How they were trained and evaluated is in
`benchmarks/MINISTRAL_SFT.md`.

| Adapter | Trained on |
| --- | --- |
| `sft150` | 150 Effi-SQL pairs (`benchmarks/sft/ministral_effi/train_effi150.jsonl`) |
| `sftall` | all 244 Effi-SQL pairs with a DuckDB-verified target (`train_effi_all.jsonl`) |

Which one to start RL from: chosen on the v7 validation set (never the test set), `sftall`
is the better adapter (30 equivalent rewrites of 100 against 18 for `sft150`). The
untrained base model scored higher than either on validation (48), so starting RL from
the base model is also defensible. Details: "Results" in `benchmarks/MINISTRAL_SFT.md`.

## 1. Check access (do not skip)

The bucket is private, in **us-east-2**:
`s3://sql-rewriting-data-617847241307-use2-20261122/datasets/v1/models/ministral-effi-sft-l4/`

Access works the same way as the shared databases (`benchmarks/S3_DATA_ACCESS.md`):
the user's AWS identity must already be granted read access to `datasets/v1/`.
Ask the user which AWS profile to use, have them sign in themselves (for example
`aws sso login --profile THEIR_PROFILE` or `aws login`), and confirm with:

```sh
aws sts get-caller-identity --profile THEIR_PROFILE
```

Never ask for, write down or commit AWS credentials. On `AccessDenied`, stop and
tell the user to ask the repository owner for access; do not try to work around it.

## 2. Download

From the repository root (the destination is gitignored, so nothing gets committed):

```sh
aws s3 sync \
  s3://sql-rewriting-data-617847241307-use2-20261122/datasets/v1/models/ministral-effi-sft-l4/ \
  ./benchmarks/results/ministral-effi-sft-l4/ \
  --region us-east-2 --profile THEIR_PROFILE
```

About 490 MB (each adapter is one 244 MB `adapter_model.safetensors`, plus
`adapter_config.json`, the training receipt and log, and the model's test responses).
Add `--exclude "*" --include "sftall/*"` to fetch only one experiment. Omit
`--profile` if the user's default credentials are the authorized ones.

## 3. Verify

`benchmarks/sft/ministral_effi_models.manifest.json` (in Git) lists every file's
size and SHA-256. Check them before using the adapter:

```sh
python - <<'EOF'
import hashlib, json
from pathlib import Path
m = json.loads(Path('benchmarks/sft/ministral_effi_models.manifest.json').read_text())
root = Path('benchmarks/results/ministral-effi-sft-l4')
bad = [n for n, f in m['files'].items()
       if not (root / n).exists() or hashlib.sha256((root / n).read_bytes()).hexdigest() != f['sha256']]
print('missing or corrupt:', bad) if bad else print('all', len(m['files']), 'files verified')
EOF
```

Re-download anything listed (you can skip files of an experiment you did not fetch).

## 4. Load

`adapter_config.json` records `base_model_name_or_path` as a Colab path; always
pass the base model explicitly, with the pinned revision.

PEFT (for RL/GRPO training on top of the SFT weights; keep the adapter trainable):

```python
from transformers import AutoTokenizer, Mistral3ForConditionalGeneration
from peft import PeftModel
BASE, REV = 'mistralai/Ministral-3-14B-Instruct-2512-BF16', 'e4cc03482199411cf0051723b3303e2c6a93c8b6'
model = Mistral3ForConditionalGeneration.from_pretrained(BASE, revision=REV, dtype='bfloat16', device_map='auto')
model = PeftModel.from_pretrained(model, 'benchmarks/results/ministral-effi-sft-l4/sftall/adapter', is_trainable=True)
tokenizer = AutoTokenizer.from_pretrained(BASE, revision=REV)
```

For a QLoRA RL run, load the base with the same `BitsAndBytesConfig` the SFT used
(NF4, double quantization, BF16 compute, `llm_int8_skip_modules=['lm_head']`; see
`train()` in `scripts/colab_ministral_sft.py`), then the adapter as above.

Merged BF16 checkpoint (for vLLM serving without LoRA support), on a machine with
about 60 GB free disk:

```sh
python scripts/colab_ministral_sft.py download --model-dir /path/base
python scripts/colab_ministral_sft.py merge --model-dir /path/base \
  --adapter benchmarks/results/ministral-effi-sft-l4/sftall/adapter --out /path/merged-sftall
```

Stack the adapters were made with: torch 2.14.0, transformers 5.22.2, PEFT 0.21.3,
bitsandbytes 0.50.2, vLLM 0.34.0.

## 5. Use the training prompt format

The SFT used the zero-shot instruction in Mistral's instruct format **without a
system prompt**: `<s>[INST]{instruction + <sql>...</sql>}[/INST]`, with the
completion `{sql}</s>`. Build prompts with `prompt_text()` in
`scripts/ministral_sft_common.py`. Do not use `tokenizer.apply_chat_template`: the
HF chat template inserts a long dated default system prompt the model never saw.
