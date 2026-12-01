import json
import modal

app = modal.App('sql-grpo-cpu-smoke')

@app.function(image=modal.Image.debian_slim(python_version='3.13'),
              cpu=1, memory=256, max_containers=1, retries=0, timeout=30,
              scaledown_window=2)
def probe():
    import platform
    import sys
    result = sum(x*x for x in range(10))
    assert result == 285
    return json.dumps({'status':'passed','remote_python':sys.version,
        'platform':platform.platform(),'result':result,'gpu_requested':False,
        'training_performed':False})
