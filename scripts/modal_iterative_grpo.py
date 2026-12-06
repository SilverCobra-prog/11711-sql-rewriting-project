"""Launch the single-node, eight-GPU iterative GRPO job on Modal."""
from pathlib import Path
import subprocess
import sys
import time

import modal

ROOT = Path(__file__).resolve().parents[1]
NODES = 8
ARTIFACT_VOLUME = "sql-rewriting-iterative-grpo-artifacts"
MODEL_VOLUME = "sql-rewriting-hf-cache"
REMOTE_ROOT = "/root/project"

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("build-essential", "libgomp1")
    .uv_pip_install(
        "torch==2.14.0", "transformers==5.22.2", "trl==1.18.2",
        "peft==0.21.3", "datasets", "accelerate", "safetensors",
        "huggingface_hub", "duckdb==1.4.3", "tokenizers",
    )
    .env({"PYTHONPATH": f"{REMOTE_ROOT}/scripts:{REMOTE_ROOT}/duckrl",
          "HF_HOME": "/root/.cache/huggingface"})
    .add_local_dir(str(ROOT / "scripts"), remote_path=f"{REMOTE_ROOT}/scripts")
    .add_local_dir(str(ROOT / "duckrl"), remote_path=f"{REMOTE_ROOT}/duckrl")
    .add_local_dir(str(ROOT / "benchmarks/results/ministral-effi-sft-l4/sftall/adapter"),
                   remote_path="/sft-adapter")
    .add_local_dir(str(ROOT / "benchmarks/splits/v7"),
                   remote_path=f"{REMOTE_ROOT}/benchmarks/splits/v7")
)

app = modal.App("sql-rewriting-iterative-grpo")
artifacts = modal.Volume.from_name(ARTIFACT_VOLUME, create_if_missing=True)
model_cache = modal.Volume.from_name(MODEL_VOLUME, create_if_missing=True)


@app.function(
    image=image,
    gpu="RTX-PRO-6000:8",
    timeout=12 * 60 * 60,
    cpu=16, memory=65536,
    volumes={"/artifacts": artifacts, "/root/.cache/huggingface": model_cache},
)
def train(max_steps: int = 50, train_hours: float = 8.0):
    rank = 0
    command = [
        sys.executable, "-m", "torch.distributed.run",
        "--standalone", "--nnodes=1", f"--nproc-per-node={NODES}",
        f"{REMOTE_ROOT}/scripts/train_iterative_grpo.py",
        "--sft-adapter", "/sft-adapter",
        "--max-steps", str(max_steps), "--train-hours", str(train_hours),
        "--output-dir", "/artifacts/ministral-sftall-iterative-grpo-a100-v1",
        "--local-run-dir", "/tmp/iterative-grpo-local",
        "--db-dir", "/tmp/iterative-grpo-dbs",
    ]
    print(f"Starting {NODES} workers on RTX PRO 6000 GPUs", flush=True)
    committed = set()
    try:
        process = subprocess.Popen(command, cwd=REMOTE_ROOT)
        while process.poll() is None:
            for marker in Path('/artifacts/ministral-sftall-iterative-grpo-a100-v1/checkpoints').glob(
                    'checkpoint-*/completed_queries.json'):
                if str(marker) not in committed:
                    artifacts.commit()
                    committed.add(str(marker))
                    print(f'Published validation checkpoint: {marker.parent}', flush=True)
            time.sleep(5)
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, command)
    finally:
        if rank == 0:
            artifacts.commit()
    if rank == 0:
        artifacts.commit()
        model_cache.commit()
        print("Committed training artifacts and model cache", flush=True)


@app.function(image=image, timeout=1200)
def preflight():
    import sys
    sys.path.insert(0, f"{REMOTE_ROOT}/scripts")
    sys.path.insert(0, f"{REMOTE_ROOT}/duckrl")
    import hashlib, json
    from pathlib import Path
    from train_iterative_grpo import iterative_tokenizer, prompt_for, load_v7_tpc_training_tasks
    from duckrl.env import IterativeRewriteEnv
    from transformers.utils import get_json_schema
    from trl.chat_template_utils import is_chat_template_prefix_preserving
    tok = iterative_tokenizer()
    tools = [IterativeRewriteEnv.profile_query, IterativeRewriteEnv.check_results, IterativeRewriteEnv.submit]
    for tool in tools:
        get_json_schema(tool)
    assert is_chat_template_prefix_preserving(tok), "Ministral template is not prefix preserving"
    text = '[TOOL_CALLS]profile_query[ARGS]{"sql": "SELECT 1"}</s>'
    result = tok.parse_response(text, prefix="[/INST]")
    assert result['tool_calls'][0]['function']['name'] == 'profile_query', result
    assert result['tool_calls'][0]['function']['arguments'] == {'sql': 'SELECT 1'}, result
    tasks, manifest = load_v7_tpc_training_tasks()
    prompt = tok.apply_chat_template(prompt_for('SELECT 1'), tools=tools, tokenize=False, add_generation_prompt=True)
    assert '[AVAILABLE_TOOLS]' in prompt
    adapter_hash = hashlib.sha256(Path('/sft-adapter/adapter_model.safetensors').read_bytes()).hexdigest()
    assert adapter_hash == '3534b9564be23eeec5e30c29cc9823744179af86918fb60e2b1572142baa1da7'
    print(json.dumps({'preflight': 'passed', 'supported_v7_training_tasks': len(tasks), 'adapter_sha256': adapter_hash, 'parsed_tool_call': result}), flush=True)
    return 'passed'


@app.local_entrypoint()
def main(max_steps: int = 50, train_hours: float = 8.0, preflight_only: bool = False):
    if max_steps < 1 or not 0 < train_hours <= 12:
        raise ValueError("max_steps must be positive and train_hours must be in (0, 12]")
    preflight.remote()
    if not preflight_only:
        train.remote(max_steps=max_steps, train_hours=train_hours)
