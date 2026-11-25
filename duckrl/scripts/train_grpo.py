"""GRPO + LoRA training of a DuckDB-aware SQL rewriter (TRL >= 1.18).

Two modes:
  single : the ORIGINAL query's DuckDB profile is in the prompt; the model answers
           once with <sql>...</sql>. Works for both Qwen3-8B and Mistral NeMo 12B.
  agent  : multi-turn. The model can call profile_query / check_results on the dev
           DB as often as it likes (up to a budget), then submit. Uses TRL's
           environment_factory. Tested template support: Qwen3. Mistral NeMo 2407
           has no TRL training template, so this mode refuses it unless --force.

Examples
  python train_grpo.py --model Qwen/Qwen3-8B --mode agent --tasks tasks.jsonl
  python train_grpo.py --model mistralai/Mistral-Nemo-Instruct-2407 --mode single --tasks tasks.jsonl

tasks.jsonl: one {"task_id": ..., "sql": ...} per line.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from duckrl import db, env  # noqa: E402

SYSTEM = """You are a SQL performance engineer for DuckDB. Rewrite the given query so that it \
returns exactly the same result (same rows, same multiplicities, same column order; same row \
order if the original has ORDER BY) on ANY database with this schema, and runs faster.
Be careful with NULLs (NOT IN vs NOT EXISTS), duplicates (DISTINCT, joins that multiply rows), \
and outer vs inner joins. If you find no safe improvement, return the original query unchanged."""

SINGLE_INSTR = """Use the profile to find where time goes (high time %, large row counts, \
misestimates). Think it through, then give the final query in <sql>...</sql>."""

AGENT_INSTR = """You have tools that run on a small dev copy of the database:
- profile_query(sql): DuckDB profile of a candidate (time %, actual vs estimated rows)
- check_results(sql): compare a candidate's rows with the original's on the dev data
- submit(sql): final answer (ends the episode)
A dev MATCH does not prove equivalence; reason about edge cases too. Always finish with submit."""


def build_prompt(schema: str, sql: str, mode: str) -> list[dict]:
    user = f"Schema:\n{schema}\n\nOriginal query:\n{sql}\n\n"
    if mode == "single":
        user += "DuckDB profile of the original (dev database):\n" + env.original_profile(sql) + "\n\n" + SINGLE_INSTR
    else:
        user += AGENT_INSTR  # the profile arrives as the environment's first observation
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def load_tasks(path: str) -> list[dict]:
    with open(path) as f:
        return [json.loads(l) for l in f if l.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--mode", choices=["single", "agent"], default="single")
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--db-dir", default="./dbs")
    ap.add_argument("--output", default=None)
    ap.add_argument("--lora-r", type=int, default=32)
    ap.add_argument("--lr", type=float, default=1e-5)
    ap.add_argument("--num-generations", type=int, default=8)
    ap.add_argument("--max-steps", type=int, default=500)
    ap.add_argument("--thinking", action="store_true", help="Qwen3 thinking mode")
    ap.add_argument("--vllm-mode", default="colocate", choices=["colocate", "server"])
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    if args.mode == "agent" and "nemo" in args.model.lower() and not args.force:
        sys.exit("Mistral NeMo has no TRL tool-calling training template. Use --mode single, "
                 "or supply a prefix-preserving template and pass --force.")

    from datasets import Dataset
    from peft import LoraConfig
    from trl import GRPOConfig, GRPOTrainer

    paths = db.build_all(args.db_dir)
    env.configure(dev_db=paths["dev"], timing_db=paths["timing"], verify_dbs=paths["verify"])
    schema = db.schema_ddl(paths["dev"])

    tasks = load_tasks(args.tasks)
    random.Random(0).shuffle(tasks)
    ds = Dataset.from_list([
        {"prompt": build_prompt(schema, t["sql"], args.mode), "sql": t["sql"], "task_id": str(t["task_id"])}
        for t in tasks])

    is_qwen = "qwen" in args.model.lower()
    cfg = GRPOConfig(
        output_dir=args.output or f"out/{args.model.split('/')[-1]}-{args.mode}",
        learning_rate=args.lr,                 # LoRA in RL wants ~10x full-FT LR
        lr_scheduler_type="constant",
        beta=0.0,                              # no KL/reference model; saves memory
        num_generations=args.num_generations,
        per_device_train_batch_size=args.num_generations,
        gradient_accumulation_steps=4,
        max_completion_length=4096 if (args.mode == "agent" or args.thinking) else 1536,
        max_tool_calling_iterations=env.CFG.max_tool_calls + 1 if args.mode == "agent" else None,
        mask_truncated_completions=True,       # don't learn from cut-off episodes
        use_vllm=True,
        vllm_mode=args.vllm_mode,
        vllm_gpu_memory_utilization=0.35,
        vllm_enable_sleep_mode=True,
        chat_template_kwargs={"enable_thinking": args.thinking} if is_qwen else None,
        temperature=1.0,
        bf16=True,
        gradient_checkpointing=True,
        max_steps=args.max_steps,
        logging_steps=1,
        log_completions=True,
        save_steps=50,
        report_to="trackio",
    )
    env.configure(max_completion_tokens=cfg.max_completion_length)  # length term in reward_single
    peft = LoraConfig(r=args.lora_r, lora_alpha=2 * args.lora_r, lora_dropout=0.0,
                      target_modules="all-linear", task_type="CAUSAL_LM")

    if args.mode == "agent":
        trainer = GRPOTrainer(model=args.model, args=cfg, train_dataset=ds, peft_config=peft,
                              reward_funcs=env.reward_env, environment_factory=env.RewriteEnv)
    else:
        trainer = GRPOTrainer(model=args.model, args=cfg, train_dataset=ds, peft_config=peft,
                              reward_funcs=env.reward_single)
    trainer.train()
    trainer.save_model()


if __name__ == "__main__":
    main()
