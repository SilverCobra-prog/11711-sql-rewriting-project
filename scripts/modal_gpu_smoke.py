"""Brief four-L4 hardware check. Does not load or train a language model."""
import json
from pathlib import Path

import modal

app = modal.App('sql-grpo-gpu-smoke')
image = modal.Image.debian_slim(python_version='3.13').uv_pip_install('torch==2.14.0')


@app.function(image=image, gpu='L4:4', cpu=2, memory=4096,
              max_containers=1, retries=0, timeout=180, scaledown_window=2)
def probe():
    import time
    import torch

    started = time.monotonic()
    if not torch.cuda.is_available() or torch.cuda.device_count() != 4:
        raise RuntimeError(f'Expected four CUDA GPUs; found {torch.cuda.device_count()}')
    devices = []
    for index in range(4):
        with torch.cuda.device(index):
            properties = torch.cuda.get_device_properties(index)
            if 'L4' not in properties.name:
                raise RuntimeError(f'Unexpected GPU: {properties.name}')
            torch.cuda.reset_peak_memory_stats(index)
            matrix = torch.ones((512, 512), device=f'cuda:{index}', dtype=torch.bfloat16)
            product = matrix @ matrix
            torch.cuda.synchronize(index)
            if not bool(torch.all(product == 512).item()):
                raise RuntimeError(f'GPU {index} matrix multiplication failed')
            devices.append({'index': index, 'name': properties.name,
                'total_memory_bytes': properties.total_memory,
                'compute_capability': list(torch.cuda.get_device_capability(index)),
                'peak_allocated_bytes': torch.cuda.max_memory_allocated(index),
                'bf16_matmul_passed': True})
            del matrix, product
            torch.cuda.empty_cache()
    return {'status': 'passed', 'scope': 'Four-L4 allocation, CUDA and BF16 matrix multiplication only',
        'training_performed': False, 'model_loaded': False, 'torch': torch.__version__,
        'cuda': torch.version.cuda, 'elapsed_seconds': time.monotonic() - started,
        'devices': devices}


@app.local_entrypoint()
def main():
    from datetime import datetime, timezone
    import time

    started = time.monotonic()
    result = probe.remote()
    result['client_wall_seconds'] = time.monotonic() - started
    result['observed_utc'] = datetime.now(timezone.utc).isoformat()
    output = Path(__file__).resolve().parents[1] / 'benchmarks/results/modal-smoke/receipt.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    print(f'Saved smoke receipt: {output}')
