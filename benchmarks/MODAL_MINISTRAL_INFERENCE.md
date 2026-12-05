# Ministral BF16 inference on Modal

`scripts/modal_ministral_generate.py` runs one zero-shot rewrite per input on a
Modal A100 80 GB GPU using BF16 weights and vLLM. It uses the SQL-only rewrite
instruction already used in this project, greedy decoding, a 32,768-token
context, and an 8,192-token output cap. It accepts CSV with `input_sql` or
project JSONL with `sql`, and writes JSONL containing each original row and its
rewrite.

The BF16 checkpoint is pinned to a specific public Hugging Face revision and is
cached in the persistent Modal Volume `sql-rewrite-ministral-models`. It has
already been downloaded. Subsequent generation runs reuse it. This avoids
storing a second ~30 GB local copy and re-downloading the weights per run.

For example, to run only the frozen OOD test rows:

```sh
modal run scripts/modal_ministral_generate.py \
  --input-path benchmarks/splits/v1/test.jsonl \
  --output-path benchmarks/results/ministral_modal_ood.jsonl \
  --split ood_test
```

The script only generates candidate SQL. Run the project's existing DuckDB
benchmark and equivalence evaluation afterward; generation latency and SQL
execution speed are separate measurements. Modal GPU and persistent Volume
usage are billed by Modal. Current GPU options and rates are listed in the
[Modal GPU guide](https://modal.com/docs/guide/gpu) and
[pricing page](https://modal.com/pricing).
