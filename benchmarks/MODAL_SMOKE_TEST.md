# Modal setup and smoke tests

Status: CPU remote execution passed. The four-L4 GPU check is blocked because Modal requires a payment method on file. Full training is held until the user explicitly requests it.

`pip install modal` installed Modal 1.6.4 into the existing Anaconda Python 3.13 environment. The shell's `python3` points to a different Homebrew Python 3.14 environment, so the setup and tests used `/opt/anaconda3/bin/python3.13 -m modal`. Browser authentication completed for workspace `sumukhv`. Credentials stay in the user's local Modal configuration and are excluded from source and results.

The user-requested `modal skills install` installed the official version-aligned skill and references under the main checkout's `.agents/skills/modal/`. These are local agent tooling; they are not bundled with the cloud workload.

## What was tested

The GPU smoke script requests one ephemeral container with four L4s. It builds an image with Python 3.13 and pinned PyTorch 2.14.0, then checks device count, GPU identity, memory and compute capability, and a small BF16 matrix multiplication on every device. It does not load Qwen, download model weights, run DuckDB rewards, or update model parameters. It has one container, no retry, and a 180-second execution timeout for this short hardware check. This is not a limit for any future training run.

The image built successfully in approximately 50 seconds. Modal rejected GPU function creation with:

> Please add a payment method to use L4 GPU functions.

No GPU was allocated, and CUDA operation has not been verified on Modal. The app subsequently showed `stopped` with zero running tasks. A payment method must be added in Modal's billing settings before repeating the GPU check. No payment method or paid plan was added by the agent. See [Modal GPU requirements](https://modal.com/docs/guide/gpu).

A separate tiny CPU-only app computed the sum of squares from 0 through 9 and verified the result 285. It returned a real remote Linux/Python 3.13.18 receipt. The CLI exited successfully; a warning concerned collection of final logs, while the returned result and stopped app state independently confirmed completion. That app also showed `stopped` with zero running tasks. This establishes authentication and basic remote execution, not GPU availability or GRPO compatibility.

The structured observations are in `modal_smoke.summary.json`. Raw local logs are under ignored `benchmarks/results/modal-smoke/` and `benchmarks/results/modal-smoke.log`.

## Reproduce only the smoke tests

```sh
# Tiny CPU-only remote check:
/opt/anaconda3/bin/python3.13 -m modal run \
  --write-result benchmarks/results/modal-smoke/cpu-receipt.json \
  scripts/modal_cpu_smoke.py

# Hardware-only GPU check, after adding a payment method:
/opt/anaconda3/bin/python3.13 -m modal run scripts/modal_gpu_smoke.py
```

These use `modal run` without detachment or deployment. The ephemeral app stops after completion or an error. No model-training endpoint or persistent GPU service is created. Image-building and CPU usage can be billable separately; no GPU runtime was obtained in this attempt.

## Full-training hold

The earlier AWS four-L4 request was stopped before training began, and its supervisor exited. The full-training goal is paused, local status records `held_by_user`, and a launcher guard rejects full AWS submissions while `USER_HOLD_FULL_TRAINING` exists. No full Modal training workflow has been started. A successful GPU hardware test would still not establish Qwen/vLLM/GRPO compatibility; that requires a separately scoped model smoke test before full training.
