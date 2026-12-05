#!/usr/bin/env python3
"""Run batched BF16 Ministral 3 14B SQL rewrites on Modal.

The first Modal run downloads the pinned Hugging Face checkpoint into a
persistent Modal Volume. Later runs reuse the cached weights.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import modal


MODEL_ID = "mistralai/Ministral-3-14B-Instruct-2512-BF16"
MODEL_REVISION = "5187c3c593fe286a388a5308cb06e5fb01ed8c11"
MODEL_DIR = "/model-cache/ministral-3-14b-instruct-2512-bf16"
MODEL_VOLUME_NAME = "sql-rewrite-ministral-models"
MAX_MODEL_LEN = 32768
MAX_NEW_TOKENS = 8192

INSTRUCTION = """Optimize the following SQL for DuckDB execution efficiency.
Preserve its complete results: duplicate rows, NULL behavior, output columns and
types, multiple result sets, and ordering where specified. Do not assume any
schema constraints, indexes, row counts, statistics, or data distribution beyond
what the SQL itself states. Do not change file paths or add limits or filters
that alter the results. Return only the complete rewritten SQL, without Markdown
or explanation. Use only read-only SELECT/WITH or EXPLAIN statements.
You have no tools, examples, execution feedback, or additional database context."""

app = modal.App("sql-rewrite-ministral-bf16")
model_volume = modal.Volume.from_name(
    MODEL_VOLUME_NAME, create_if_missing=True, version=2
)
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("vllm", "transformers", "huggingface_hub")
)
download_image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "huggingface_hub"
)


@app.function(
    image=download_image,
    timeout=4 * 60 * 60,
    volumes={"/model-cache": model_volume},
)
def download_weights() -> str:
    from huggingface_hub import snapshot_download

    model_path = Path(MODEL_DIR)
    if not (model_path / "config.json").exists():
        snapshot_download(
            repo_id=MODEL_ID,
            revision=MODEL_REVISION,
            local_dir=str(model_path),
        )
        model_volume.commit()
    return f"{MODEL_ID}@{MODEL_REVISION} cached at {MODEL_DIR}"


@app.function(
    image=image,
    gpu="A100-80GB",
    timeout=24 * 60 * 60,
    max_containers=1,
    volumes={"/model-cache": model_volume},
)
def generate_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    import os

    os.environ.setdefault("HF_HOME", "/model-cache/huggingface")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

    from huggingface_hub import snapshot_download

    model_path = Path(MODEL_DIR)
    if not (model_path / "config.json").exists():
        snapshot_download(
            repo_id=MODEL_ID,
            revision=MODEL_REVISION,
            local_dir=str(model_path),
        )
        model_volume.commit()

    from transformers import AutoTokenizer
    from vllm import LLM, SamplingParams

    tokenizer = AutoTokenizer.from_pretrained(
        str(model_path), local_files_only=True
    )
    prompts: list[str] = []
    for row in records:
        sql = row["input_sql"]
        message = f"{INSTRUCTION}\n<sql>\n{sql}\n</sql>"
        prompts.append(
            tokenizer.apply_chat_template(
                [{"role": "user", "content": message}],
                tokenize=False,
                add_generation_prompt=True,
            )
        )

    llm = LLM(
        model=str(model_path),
        tokenizer=str(model_path),
        dtype="bfloat16",
        max_model_len=MAX_MODEL_LEN,
        max_num_seqs=2,
        max_num_batched_tokens=4096,
        gpu_memory_utilization=0.90,
        trust_remote_code=True,
    )
    sampling = SamplingParams(
        temperature=0.0,
        max_tokens=MAX_NEW_TOKENS,
        seed=0,
    )
    results = llm.generate(prompts, sampling_params=sampling, use_tqdm=False)

    output: list[dict[str, Any]] = []
    for row, request in zip(records, results, strict=True):
        candidate = request.outputs[0]
        output.append(
            {
                **row,
                "model_id": MODEL_ID,
                "model_revision": MODEL_REVISION,
                "precision": "bfloat16",
                "generation_status": "generated",
                "rewritten_sql": candidate.text,
                "output_tokens": len(candidate.token_ids),
                "finish_reason": candidate.finish_reason,
            }
        )
    return output


def read_input(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    else:
        with path.open(encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]

    for i, row in enumerate(rows):
        if "input_sql" not in row and "sql" in row:
            row["input_sql"] = row["sql"]
        if "input_sql" not in row:
            raise ValueError(f"Row {i} is missing the required input_sql field")
    return rows


@app.local_entrypoint()
def main(
    input_path: str = "",
    output_path: str = "",
    split: str = "",
    download_only: bool = False,
):
    if download_only:
        print(download_weights.remote())
        return
    if not input_path or not output_path:
        raise ValueError("Pass --input-path and --output-path, or use --download-only")
    source = Path(input_path)
    destination = Path(output_path)
    records = read_input(source)
    if split:
        records = [row for row in records if row.get("split") == split]
    if not records:
        raise ValueError(f"No input rows selected from {source} (split={split!r})")
    completed = generate_records.remote(records)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8") as f:
        for row in completed:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"Wrote {len(completed)} BF16 Ministral rewrites to {destination}")
