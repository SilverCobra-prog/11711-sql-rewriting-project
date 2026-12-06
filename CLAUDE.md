# Project rules for Claude

## Data splits: never train on held-out data

- Use dataset split **v7** (`benchmarks/splits/v7/`) for new training and evaluation code,
  and name it explicitly (no "latest" lookups).
- Train (SFT, RL/GRPO, few-shot example selection, reward tuning) **only** on v7's
  `train.jsonl`, `golden.jsonl` or `silver.jsonl`, or on files built from them.
- **Never train on, or pick few-shot examples from:**
  - `validation.jsonl`: 150 held-out golden queries. Use it only to choose between
    models, checkpoints and settings (for example which SFT adapter to start RL from,
    when to stop RL).
  - `test.jsonl` / `ood_test.jsonl`: the OOD test set. Use it only for final reporting,
    never to choose anything.
  - Older splits' `golden.jsonl` (v4-v6) and any `golden_additions_*.jsonl`: they contain
    the validation queries and their rewrites.
  - `benchmarks/sft/ministral_effi/eval_*.jsonl`: evaluation inputs.
- v7 also dropped 119 training rows that nearly copy a validation query
  (`removed_for_validation_overlap.jsonl`); do not add them back.
- Before training on any new data file, run
  `python scripts/check_test_contamination.py --split v7 --also <file>` and do not train
  if it reports FAIL. It compares against the test set and validation.
- One deliberate exception: the Ministral SFT (`benchmarks/MINISTRAL_SFT.md`) trains on
  Effi-SQL, which is part of the OOD test set, so the check reports the
  `benchmarks/sft/ministral_effi/train_*.jsonl` rows against their own Effi-SQL test
  queries. Any model built on that SFT (including RL started from its adapters) must be
  evaluated on the other 271 test queries (`eval_test271.jsonl`), never on Effi-SQL.
  That SFT data has no overlap with validation.
- If a task seems to need held-out data for training, stop and ask the user.

See `benchmarks/splits/v7/README.md` for how v7 was built (`scripts/make_split_v7.py`).
