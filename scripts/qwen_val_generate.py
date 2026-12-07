"""Zero-shot Qwen3.5-9B rewrites for the 100 v7 validation queries, on a local GPU.

Same protocol as scripts/colab_zero_shot.py (the Qwen zero-shot test run): pinned model
revision, bitsandbytes NF4 + double quantization with FP16 compute, the unchanged
INSTRUCTION + <sql> user message, chat template with enable_thinking=False, greedy,
at most 8,192 new tokens, one candidate per query, no feedback or retries.

Writes responses.jsonl in the format scripts/evaluate_ministral_sft.py reads.
Resumable: queries already in responses.jsonl are skipped. Needs a CUDA GPU with
torch, transformers 5.24.1, accelerate 1.16.0 and bitsandbytes 0.50.2.

    python scripts/qwen_val_generate.py --out benchmarks/results/qwen35-9b-val/val_qwen_zeroshot
    uv run scripts/evaluate_ministral_sft.py --results benchmarks/results/qwen35-9b-val --experiments val_qwen_zeroshot
"""
import argparse
import ast
from datetime import datetime, timezone
import importlib.metadata
import json
from pathlib import Path
import time

MODEL = 'Qwen/Qwen3.5-9B'
REVISION = 'c202236235762e1c871ad0ccb60c8ee5ba337b9a'
MAX_NEW = 8192
CONTEXT = 32768


def instruction(repo):
    tree = ast.parse((repo / 'scripts/blind_rewrite_pass.py').read_text(encoding='utf-8'))
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'INSTRUCTION' for t in n.targets))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--limit', type=int)
    args = p.parse_args()
    import torch
    from transformers import AutoTokenizer, BitsAndBytesConfig, Qwen3_5ForCausalLM

    rows = [json.loads(l) for l in (args.repo / 'benchmarks/sft/ministral_effi/eval_golden_val100.jsonl')
            .read_text(encoding='utf-8').splitlines() if l.strip()]
    val = {r['query_index'] for r in map(json.loads, (args.repo / 'benchmarks/splits/v7/validation.jsonl')
           .read_text(encoding='utf-8').splitlines())}
    assert len(rows) == 100 and {r['query_index'] for r in rows} == val, 'eval file must match v7 validation'
    text_instruction = instruction(args.repo)

    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / 'responses.jsonl'
    done = {json.loads(l)['query_index'] for l in out.read_text(encoding='utf-8').splitlines() if l.strip()} \
        if out.exists() else set()

    tok = AutoTokenizer.from_pretrained(MODEL, revision=REVISION)

    def encode(sql):
        messages = [{'role': 'user', 'content': text_instruction + '\n<sql>\n' + sql + '\n</sql>'}]
        return tok.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                       enable_thinking=False, return_dict=True, return_tensors='pt')

    lengths = [encode(r['sql'])['input_ids'].shape[-1] for r in rows]
    if max(lengths) + MAX_NEW > CONTEXT:
        raise ValueError('a full prompt exceeds the 32,768-token budget')
    versions = {n: importlib.metadata.version(n) for n in ('torch', 'transformers', 'accelerate', 'bitsandbytes')}
    receipt = {'model': MODEL, 'revision': REVISION, 'quantization': 'bitsandbytes-nf4-double-quant',
               'compute_dtype': 'float16', 'decoding': 'greedy', 'max_new_tokens': MAX_NEW,
               'enable_thinking': False, 'context_limit': CONTEXT, 'max_prompt_tokens': max(lengths),
               'gpu': torch.cuda.get_device_name(0), 'software': versions, 'engine': 'transformers.generate',
               'protocol_source': 'scripts/colab_zero_shot.py', 'eval_file': 'eval_golden_val100.jsonl'}
    (args.out / 'responses.receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    pending = [r for r in rows if r['query_index'] not in done][:args.limit]
    print(f'{len(done)} done, {len(pending)} to generate; longest prompt {max(lengths)} tokens', flush=True)
    if not pending:
        return
    torch.manual_seed(0)
    model = Qwen3_5ForCausalLM.from_pretrained(
        MODEL, revision=REVISION,
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                                               bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.float16),
        dtype=torch.float16, device_map={'': 0}, attn_implementation='sdpa').eval()
    eos = model.generation_config.eos_token_id
    eos = eos if isinstance(eos, list) else [eos]
    for n, r in enumerate(pending, 1):
        encoded = {k: v.to('cuda') for k, v in encode(r['sql']).items()}
        prompt_len = encoded['input_ids'].shape[-1]
        start = time.perf_counter()
        with torch.inference_mode():
            output = model.generate(**encoded, max_new_tokens=MAX_NEW, do_sample=False, use_cache=True,
                                    logits_to_keep=1, pad_token_id=tok.eos_token_id)
        torch.cuda.synchronize()
        tokens = output[0, prompt_len:].tolist()
        del output, encoded
        finished = bool(tokens and tokens[-1] in eos)
        record = {'eval_set': 'golden_val100', 'query_index': r['query_index'], 'dataset': r['dataset'],
                  'query_id': r['query_id'], 'input_sha256': r['input_sha256'],
                  'text': tok.decode(tokens, skip_special_tokens=True),
                  'finish_reason': 'stop' if finished else 'length',
                  'prompt_tokens': prompt_len, 'completion_tokens': len(tokens),
                  'generation_seconds': round(time.perf_counter() - start, 2),
                  'received_utc': datetime.now(timezone.utc).isoformat()}
        with out.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + '\n')
        print(f'[{len(done) + n}/100] {r["query_index"]} {record["finish_reason"]} '
              f'{len(tokens)} tok {record["generation_seconds"]}s', flush=True)


if __name__ == '__main__':
    main()
