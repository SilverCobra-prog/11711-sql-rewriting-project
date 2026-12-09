# Same-plan reward penalty pilot

Three independent fresh-LoRA GRPO runs on the same 100 training queries, 25 updates each. The sole reward change is the same-AST-or-physical-plan penalty. Invalid outputs and timeouts remain -2.

| Penalty | Updates | Training queries | Logged trajectories | Same AST/plan | Changed, equivalent plan | Failed |
|---|---:|---:|---:|---:|---:|---:|
| -0.5 | 25 | 100 | 400 | 12.0% | 7.0% | 81.0% |
| -1 | 25 | 100 | 400 | 10.5% | 6.8% | 82.8% |
| -2 | 25 | 100 | 400 | 10.5% | 4.2% | 85.2% |

These are training outcomes, not held-out results. Raw mean rewards use different reward scales and cannot establish which penalty generalizes best. The full per-trajectory journals and per-step logs are saved alongside the adapters.

## Execution hardware

| Penalty | GPU | GPU count | Rollout backend |
|---|---|---:|---|
| -0.5 | NVIDIA RTX PRO 6000 Blackwell Server Edition | 1 | vllm |
| -1 | NVIDIA A100-SXM4-80GB | 1 | vllm |
| -2 | NVIDIA RTX PRO 6000 Blackwell Server Edition | 1 | vllm |

Hardware and rollout backends may differ because of capacity limits. These can affect sampling and measured SQL timings, so this is an exploratory pilot rather than a strictly controlled hardware-matched ablation.
