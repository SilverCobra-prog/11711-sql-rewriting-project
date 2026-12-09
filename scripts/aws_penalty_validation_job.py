"""SageMaker inference-only validation worker for one frozen penalty adapter."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    root=Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable,'-m','pip','uninstall','-y','torchvision','torchaudio','torchtext','flash-attn','torchao'],check=True)
    subprocess.run([sys.executable,'-m','pip','install','--upgrade','torch==2.14.0','transformers==5.22.2','trl==1.18.2','peft==0.21.3','vllm==0.34.0','duckdb==1.4.3','datasets','accelerate','safetensors','huggingface_hub','pillow'],check=True)
    os.environ.update(PYTHONPATH=f'{root}/scripts:{root}/duckrl',HF_HOME='/opt/ml/hf-cache',TOKENIZERS_PARALLELISM='false',OMP_NUM_THREADS='2',PYTORCH_CUDA_ALLOC_CONF='expandable_segments:True')
    if not Path('/validation').exists():Path('/validation').symlink_to('/opt/ml/input/data/validation',target_is_directory=True)
    arm=os.environ['VALIDATION_ARM']
    out=Path('/opt/ml/checkpoints')/arm
    subprocess.run([sys.executable,'-m','torch.distributed.run','--standalone','--nnodes=1','--nproc-per-node=1',str(root/'scripts/evaluate_penalty_model.py'),
        '--arm',arm,'--adapter','/opt/ml/input/data/adapter','--out',str(out)],cwd=root,check=True)
    receipt=json.loads((out/'generation_receipt.json').read_text())
    if receipt['queries']!=100 or receipt['optimizer_updates']!=0:raise ValueError('Incomplete or non-frozen validation')
    dest=Path('/opt/ml/model')
    dest.mkdir(exist_ok=True)
    for name in ['responses.jsonl','generation_receipt.json']:shutil.copy2(out/name,dest/name)
    print('VALIDATION_WORKER_COMPLETE '+arm,flush=True)


if __name__=='__main__':main()
