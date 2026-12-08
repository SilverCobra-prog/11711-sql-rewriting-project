"""Colab-side steps for the Ministral 3 14B Effi-SQL SFT experiments.

    python colab_ministral_sft.py download --model-dir /content/models/ministral
    python colab_ministral_sft.py train    --model-dir M --data train.jsonl --out DIR [--max-steps N]
    python colab_ministral_sft.py merge    --model-dir M --adapter DIR/adapter --out MERGED
    python colab_ministral_sft.py generate --model-dir M_OR_MERGED --eval a.jsonl [--eval b.jsonl] --out responses.jsonl
    python colab_ministral_sft.py iterative-grpo --model-dir M --query-set Q.jsonl --prepared-dir P --out DIR --penalty 1

Each step runs in its own process so GPU memory is released in between. Prompts are
token IDs built from tokenizer.json in the Mistral instruct format without a system
prompt (ministral_sft_common.prompt_text), identical in training and generation.

Training is QLoRA: the frozen base is loaded in 4-bit NF4 (double quantization, BF16
compute) and only FP32 LoRA adapters train. The merge adds each LoRA update (B @ A * alpha / r) to the matching tensor of the base
checkpoint's own safetensors shards, keeping every tensor name, shard and file of the
base model, so vLLM loads the merged model exactly as it loads the base.
"""
import argparse
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ministral_sft_common as common  # noqa: E402

BOS, INST, END_INST, EOS = 1, 3, 4, 2


def tokenizer(model_dir):
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(Path(model_dir) / 'tokenizer.json'))
    probe = tok.encode('<s>[INST]x[/INST]y</s>', add_special_tokens=False).ids
    if [probe[0], probe[1], probe[-3], probe[-1]] != [BOS, INST, END_INST, EOS]:
        raise ValueError(f'Unexpected special-token IDs {probe}')
    return tok


def prompt_ids(tok, sql):
    ids = tok.encode(common.prompt_text(sql), add_special_tokens=False).ids
    if ids[0] != BOS or ids.count(INST) != 1 or ids[-1] != END_INST:
        raise ValueError('Prompt did not tokenize to <s>[INST]...[/INST]')
    return ids


def download(args):
    from huggingface_hub import snapshot_download
    path = snapshot_download(common.MODEL, revision=common.REVISION, local_dir=args.model_dir,
                             ignore_patterns=common.DOWNLOAD_IGNORE)
    files = sorted(p.name for p in Path(path).iterdir() if p.is_file())
    Path(args.model_dir, 'download_receipt.json').write_text(json.dumps(
        {'model': common.MODEL, 'revision': common.REVISION, 'files': files}, indent=2))
    tokenizer(args.model_dir)
    print('Downloaded', common.MODEL, common.REVISION, files, flush=True)


def load_qlora(model_dir, lora_dropout=None):
    """QLoRA model for training: NF4 base (output head unquantized) + FP32 LoRA adapters on
    the 280 language-model projections. Shared by SFT (train) and GRPO (ministral_grpo)."""
    import torch
    import bitsandbytes as bnb
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import BitsAndBytesConfig, Mistral3ForConditionalGeneration
    cfg = dict(common.TRAINING)
    if lora_dropout is not None:
        cfg['lora_dropout'] = lora_dropout
    args = argparse.Namespace(model_dir=model_dir)
    # QLoRA: the frozen base is stored in 4-bit NF4 with double quantization and computes in
    # BF16; only the LoRA adapters (kept in FP32) train. The output head is not quantized
    # (precision-sensitive). The vision tower and projector may be quantized too: training is
    # text-only, so they never run, and the merge uses the BF16 checkpoint shards anyway.
    quantization = BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type=cfg['quant_type'], bnb_4bit_use_double_quant=cfg['double_quant'],
        bnb_4bit_compute_dtype=torch.bfloat16, llm_int8_skip_modules=['lm_head'])
    model = Mistral3ForConditionalGeneration.from_pretrained(
        args.model_dir, dtype=torch.bfloat16, device_map={'': 0}, attn_implementation='sdpa',
        quantization_config=quantization)
    model.config.use_cache = False
    if hasattr(model.config, 'text_config'):
        model.config.text_config.use_cache = False
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True,
                                            gradient_checkpointing_kwargs={'use_reentrant': False})
    quantized = [n for n, m in model.named_modules() if isinstance(m, bnb.nn.Linear4bit)]
    language = [n for n in quantized if 'language_model' in n and re.search(cfg['lora_target'], n)]
    layers = model.config.text_config.num_hidden_layers
    if len(language) != 7 * layers or any(n.endswith('lm_head') for n in quantized):
        raise ValueError(f'Expected all {7 * layers} language-model projections in NF4 and an unquantized '
                         f'lm_head; got {len(language)} of {len(quantized)} 4-bit modules')
    print(f'QLoRA base: {len(language)} language-model projections in NF4 '
          f'({len(quantized) - len(language)} other frozen 4-bit layers, e.g. vision tower), '
          f'{torch.cuda.memory_allocated() / 2**30:.1f} GiB on the GPU after loading', flush=True)
    lora = LoraConfig(r=cfg['lora_r'], lora_alpha=cfg['lora_alpha'], lora_dropout=cfg['lora_dropout'],
                      target_modules=cfg['lora_target'], bias='none', task_type='CAUSAL_LM')
    model = get_peft_model(model, lora)
    wrapped = [n for n, m in model.named_modules() if hasattr(m, 'lora_A') and len(getattr(m, 'lora_A', {}))]
    layers = model.config.text_config.num_hidden_layers
    if len(wrapped) != 7 * layers or any('vision' in n or 'projector' in n for n in wrapped):
        raise ValueError(f'LoRA wrapped {len(wrapped)} modules; expected {7 * layers} language-model projections')
    for p in model.parameters():
        if p.requires_grad:
            p.data = p.data.float()
    print(f'LoRA modules {len(wrapped)}, trainable parameters '
          f'{sum(p.numel() for p in model.parameters() if p.requires_grad):,}', flush=True)
    return model


def train(args):
    import torch
    import bitsandbytes as bnb
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import BitsAndBytesConfig, Mistral3ForConditionalGeneration

    cfg = dict(common.TRAINING)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    tok = tokenizer(args.model_dir)
    rows = common.read_jsonl(args.data)
    if args.limit:
        rows = rows[:args.limit]
    examples = []
    for r in rows:
        p = prompt_ids(tok, r['original_sql'])
        c = tok.encode(common.completion_text(r['target_sql']), add_special_tokens=False).ids
        if c[-1] != EOS:
            raise ValueError('Completion must end with </s>')
        if len(p) + len(c) > cfg['max_seq_len']:
            raise ValueError(f'query {r["query_index"]}: {len(p) + len(c)} tokens exceeds max_seq_len')
        examples.append((r['query_index'], p, c))

    random.seed(cfg['seed']); torch.manual_seed(cfg['seed'])
    model = load_qlora(args.model_dir)
    trainable = [p for p in model.parameters() if p.requires_grad]

    accumulation = cfg['gradient_accumulation']
    steps_per_epoch = math.ceil(len(examples) / accumulation)
    total_steps = args.max_steps or steps_per_epoch * cfg['epochs']
    warmup = max(1, round(cfg['warmup_ratio'] * total_steps))
    optimizer = torch.optim.AdamW(trainable, lr=cfg['learning_rate'], weight_decay=cfg['weight_decay'])
    schedule = torch.optim.lr_scheduler.LambdaLR(optimizer, lambda s: (s + 1) / warmup if s < warmup else
        0.5 * (1 + math.cos(math.pi * (s - warmup) / max(1, total_steps - warmup))))
    model.train()
    log = (out / 'training_log.jsonl').open('w')
    step, started, order = 0, time.time(), []
    while step < total_steps:
        epoch = list(range(len(examples))); random.shuffle(epoch); order += epoch
        for start in range(0, len(epoch), accumulation):
            batch = [examples[i] for i in epoch[start:start + accumulation]]
            tokens = sum(len(c) for _, _, c in batch)
            total = 0.0
            for _, p, c in batch:
                ids = torch.tensor([p + c], device='cuda')
                labels = torch.tensor([[-100] * len(p) + c], device='cuda')
                with torch.autocast('cuda', dtype=torch.bfloat16):
                    loss = model(input_ids=ids, labels=labels).loss
                # Token-weighted mean over the accumulated batch.
                (loss * len(c) / tokens).backward()
                total += loss.item() * len(c) / tokens
            norm = torch.nn.utils.clip_grad_norm_(trainable, cfg['max_grad_norm']).item()
            optimizer.step(); schedule.step(); optimizer.zero_grad(set_to_none=True)
            step += 1
            record = {'step': step, 'loss': total, 'grad_norm': norm, 'lr': schedule.get_last_lr()[0],
                      'completion_tokens': tokens, 'seconds': round(time.time() - started, 1)}
            log.write(json.dumps(record) + '\n'); log.flush()
            print('TRAIN_STEP', json.dumps(record), flush=True)
            if step >= total_steps:
                break
    log.close()
    model.save_pretrained(out / 'adapter')
    receipt = {'model': common.MODEL, 'revision': common.REVISION, 'data': Path(args.data).name,
               'data_sha256': common.sha256_file(args.data), 'examples': len(examples),
               'optimizer_steps': step, 'total_steps': total_steps, 'training': cfg,
               'train_seconds': round(time.time() - started, 1), 'peak_gpu_bytes': torch.cuda.max_memory_allocated(),
               'gpu': torch.cuda.get_device_name(0), 'example_order': [examples[i][0] for i in order[:step * accumulation]]}
    (out / 'training_receipt.json').write_text(json.dumps(receipt, indent=2))
    print('TRAINING_DONE', json.dumps({k: receipt[k] for k in ('examples', 'optimizer_steps', 'train_seconds')}), flush=True)


def merge(args):
    import torch
    from safetensors import safe_open
    from safetensors.torch import load_file, save_file

    base, out = Path(args.model_dir), Path(args.out)
    adapter_dir = Path(args.adapter)
    config = json.loads((adapter_dir / 'adapter_config.json').read_text())
    scale = config['lora_alpha'] / config['r']
    lora = load_file(str(adapter_dir / 'adapter_model.safetensors'))
    index = json.loads((base / 'model.safetensors.index.json').read_text())
    names = list(index['weight_map'])

    # PEFT name: base_model.model.<module path>.lora_A.weight -> checkpoint tensor of that module.
    deltas = {}
    for key in lora:
        if not key.endswith('lora_A.weight'):
            continue
        module = key[len('base_model.model.'):-len('.lora_A.weight')]
        match = re.search(r'layers\.(\d+)\.(.+)$', module)
        suffix = f'layers.{match[1]}.{match[2]}.weight'
        candidates = [n for n in names if 'language_model' in n and n.endswith('.' + suffix)]
        if len(candidates) != 1:
            raise ValueError(f'{module}: {len(candidates)} checkpoint tensors match {suffix}')
        deltas[candidates[0]] = (lora[key], lora[key.replace('lora_A', 'lora_B')])
    if len(deltas) != len([k for k in lora if k.endswith('lora_A.weight')]):
        raise ValueError('Two LoRA modules map to the same checkpoint tensor')

    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for path in base.iterdir():   # config, tokenizer, templates: unchanged
        if path.is_file() and not path.name.endswith('.safetensors'):
            shutil.copy2(path, out / path.name)
    merged = 0
    for shard in sorted(set(index['weight_map'].values())):
        tensors = {}
        with safe_open(str(base / shard), framework='pt', device=device) as reader:
            metadata = reader.metadata()
            for name in reader.keys():
                tensor = reader.get_tensor(name)
                if name in deltas:
                    a, b = (t.to(device, torch.float32) for t in deltas[name])
                    if (b.shape[0], a.shape[1]) != tuple(tensor.shape):
                        raise ValueError(f'{name}: LoRA shape {(b.shape[0], a.shape[1])} != {tuple(tensor.shape)}')
                    tensor = (tensor.float() + scale * (b @ a)).to(tensor.dtype)
                    merged += 1
                tensors[name] = tensor.cpu()
        save_file(tensors, str(out / shard), metadata=metadata or {'format': 'pt'})
        del tensors
        if device == 'cuda':
            torch.cuda.empty_cache()
    if merged != len(deltas):
        raise ValueError(f'Merged {merged} of {len(deltas)} LoRA updates')
    (out / 'merge_receipt.json').write_text(json.dumps({'adapter': str(adapter_dir), 'scale': scale,
                                                        'merged_tensors': merged}, indent=2))
    print('MERGE_DONE', merged, 'tensors', flush=True)


def generate(args):
    from vllm import LLM, SamplingParams
    from vllm.inputs import TokensPrompt

    tok = tokenizer(args.model_dir)
    jobs = []
    for path in args.eval:
        rows = common.read_jsonl(path)
        if args.limit:
            rows = rows[:args.limit]
        jobs += [(Path(path).stem, r, prompt_ids(tok, r['sql'])) for r in rows]
    longest = max(len(p) for _, _, p in jobs)
    if longest >= common.MAX_MODEL_LEN:
        raise ValueError(f'Prompt of {longest} tokens does not fit max_model_len')
    # BF16 on an A100 (40/80 GB). A 24 GB L4 cannot hold the 28 GB of BF16 weights, so an L4
    # run serves every experiment (base included) with FP8 weights instead.
    llm = LLM(model=args.model_dir, tokenizer=args.model_dir, tokenizer_mode='hf', config_format='hf',
              load_format='safetensors', dtype='bfloat16', max_model_len=common.MAX_MODEL_LEN,
              gpu_memory_utilization=0.90, limit_mm_per_prompt={'image': 0}, seed=0,
              **({'quantization': args.quantization} if args.quantization != 'none' else {}))
    params = [SamplingParams(temperature=0.0, max_tokens=min(common.MAX_NEW_TOKENS, common.MAX_MODEL_LEN - len(p)),
                             seed=0) for _, _, p in jobs]
    started = time.time()
    outputs = llm.generate([TokensPrompt(prompt_token_ids=p) for _, _, p in jobs], params)
    records = []
    for (eval_set, r, p), output in zip(jobs, outputs):
        choice = output.outputs[0]
        records.append({'eval_set': eval_set, 'query_index': r['query_index'], 'dataset': r['dataset'],
                        'query_id': r['query_id'], 'input_sha256': r['input_sha256'],
                        'prompt_tokens': len(p), 'completion_tokens': len(choice.token_ids),
                        'finish_reason': choice.finish_reason, 'text': choice.text})
    common.write_jsonl(args.out, records)
    Path(args.out).with_suffix('.receipt.json').write_text(json.dumps({
        'model_dir': args.model_dir, 'serving_quantization': args.quantization, 'requests': len(records), 'seconds': round(time.time() - started, 1),
        'temperature': 0.0, 'max_new_tokens': common.MAX_NEW_TOKENS, 'max_model_len': common.MAX_MODEL_LEN,
        'finish_reasons': {k: sum(r['finish_reason'] == k for r in records) for k in {r['finish_reason'] for r in records}},
    }, indent=2))
    print('GENERATION_DONE', len(records), 'responses', flush=True)


def iterative_grpo(args):
    """Multi-turn GRPO (scripts/train_iterative_grpo.py) on one GPU with a training subset.

    Prepares the subset's databases and DuckDB fixtures (grpo_golden.py, cached by receipt
    across runs), trains under torchrun with one process, then keeps the adapter and logs in
    --out/adapter and --out/rl and deletes the optimizer checkpoints (about 1 GB each).
    """
    import subprocess
    scripts = Path(__file__).resolve().parent
    limit = ['--limit', str(args.limit)] if args.limit else []
    subprocess.run([sys.executable, '-u', str(scripts / 'grpo_golden.py'), '--prepare', args.prepared_dir,
                    '--query-set', args.query_set, *limit], check=True)
    out = Path(args.out); run_dir = out / 'rl'
    subprocess.run([sys.executable, '-m', 'torch.distributed.run', '--standalone', '--nnodes=1', '--nproc-per-node=1',
                    str(scripts / 'train_iterative_grpo.py'), '--golden-prepared-dir', args.prepared_dir,
                    '--query-set', args.query_set, *(['--limit-queries', str(args.limit)] if args.limit else []),
                    '--same-plan-penalty', str(args.penalty), '--model-dir', args.model_dir,
                    '--output-dir', str(run_dir), '--train-hours', str(args.train_hours),
                    '--db-dir', '/content/iterative-grpo-dbs', '--local-run-dir', '/content/iterative-grpo-local',
                    '--experiment', args.experiment, '--quantization', args.quantization], check=True)
    adapter = run_dir / 'adapter'
    if not (adapter / 'adapter_model.safetensors').exists():
        raise FileNotFoundError(f'training finished without {adapter}/adapter_model.safetensors')
    shutil.copytree(adapter, out / 'adapter', dirs_exist_ok=True)
    shutil.rmtree(run_dir / 'checkpoints', ignore_errors=True)
    receipt = run_dir / 'grpo_training.json'
    print('ITERATIVE_GRPO_DONE', 'complete' if receipt.exists() else 'stopped at the time limit (grpo_progress.json)', flush=True)


def toolloop(args):
    import ministral_toolloop_eval
    ministral_toolloop_eval.run(args)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('download'); p.add_argument('--model-dir', required=True)
    p = sub.add_parser('train'); p.add_argument('--model-dir', required=True); p.add_argument('--data', required=True)
    p.add_argument('--out', required=True); p.add_argument('--max-steps', type=int); p.add_argument('--limit', type=int)
    p = sub.add_parser('grpo', help='single-turn GRPO reward smoke test (scripts/ministral_grpo.py)')
    p.add_argument('--model-dir', required=True); p.add_argument('--tasks', required=True)
    p.add_argument('--out', required=True); p.add_argument('--penalty', type=float, required=True)
    p.add_argument('--db-dir', required=True); p.add_argument('--max-steps', type=int, default=50)
    p.add_argument('--train-hours', type=float, default=7.0)
    p = sub.add_parser('iterative-grpo', help='multi-turn GRPO on a golden subset (scripts/train_iterative_grpo.py)')
    p.add_argument('--model-dir', required=True); p.add_argument('--query-set', required=True)
    p.add_argument('--prepared-dir', required=True); p.add_argument('--out', required=True)
    p.add_argument('--penalty', type=float, required=True); p.add_argument('--experiment', required=True)
    p.add_argument('--train-hours', type=float, default=20.0); p.add_argument('--limit', type=int)
    p.add_argument('--quantization', choices=('none', 'nf4'), default='none', help='nf4 = QLoRA (40 GB A100)')
    p = sub.add_parser('merge'); p.add_argument('--model-dir', required=True); p.add_argument('--adapter', required=True)
    p.add_argument('--out', required=True)
    p = sub.add_parser('generate'); p.add_argument('--model-dir', required=True)
    p.add_argument('--eval', action='append', required=True); p.add_argument('--out', required=True)
    p.add_argument('--limit', type=int, help='first N rows of each eval file (smoke test)')
    p.add_argument('--quantization', choices=('none', 'fp8'), default='none', help='vLLM weight quantization')
    p = sub.add_parser('toolloop', help='iterative-GRPO tool loop, greedy (scripts/ministral_toolloop_eval.py)')
    p.add_argument('--model-dir', required=True); p.add_argument('--eval', action='append', required=True)
    p.add_argument('--out', required=True); p.add_argument('--split', required=True); p.add_argument('--work', required=True)
    p.add_argument('--limit', type=int); p.add_argument('--quantization', choices=('none', 'fp8'), default='none')
    args = parser.parse_args()
    os.environ.setdefault('TOKENIZERS_PARALLELISM', 'false')
    if args.command == 'grpo':
        import ministral_grpo
        return ministral_grpo.train(args)
    {'download': download, 'train': train, 'merge': merge, 'generate': generate, 'toolloop': toolloop,
     'iterative-grpo': iterative_grpo}[args.command](args)


if __name__ == '__main__':
    main()
