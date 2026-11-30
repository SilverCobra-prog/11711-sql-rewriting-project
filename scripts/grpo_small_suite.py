"""Small matched GRPO ablations: GPU generation/training; CPU validation afterward."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

from grpo_common import ROOT, BASE, MODEL, REVISION, checksum, read_jsonl, digest
from grpo_small_common import VERSION, ARMS, EVALUATIONS, save, load_frozen
COMPLETION_TOKENS=1024
CONTEXT_LIMIT=4096


def configure(directory, arm):
    import colab_grpo as core
    core.EXPERIMENT = VERSION + ':' + arm['id']
    core.TASKS = directory / 'inputs/train.jsonl'
    core.TASK_MANIFEST = directory / 'inputs/train_manifest.json'
    return core


def prepare_contexts(directory):
    import colab_grpo as core
    sys.path.insert(0, str(ROOT / 'duckrl'))
    from duckrl import env
    from grpo_explain import training_inputs
    manifest, train, validation = load_frozen(directory / 'inputs')
    sets, receipts = core.build_databases(directory / 'dbs')
    env.configure(threads=2, memory_limit='4GB', orig_timeout_s=60, verify_timeout_s=None)
    context = directory / 'contexts'; context.mkdir(exist_ok=True)
    training_inputs(train, sets, env, context / 'train_explain_analyze.jsonl')
    training_inputs(validation, sets, env, context / 'validation_explain_analyze.jsonl')
    save(context / 'databases.json', receipts)
    save(directory / 'preflight.json', {'status': 'complete', 'manifest_sha256': checksum(directory / 'inputs/manifest.json'),
        'train': len(train), 'validation': len(validation), 'test_queries_used': 0})


def train_arm(directory, arm_id, use_vllm=False, probe=False, train_hours=None):
    from transformers import set_seed
    arm = next(a for a in ARMS if a['id'] == arm_id) if not probe else {
        'id': 'vllm-probe', 'input_mode': 'explain', 'reward_mode': 'current', 'generations': 3, 'steps': 2}
    core = configure(directory, arm)
    run = directory / 'arms' / arm['id']; run.mkdir(parents=True, exist_ok=True)
    context_rows = read_jsonl(directory / 'contexts/train_explain_analyze.jsonl')[:arm['steps'] * 4]
    (run / 'train_explain_analyze.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in context_rows))
    sys.path.insert(0, str(ROOT / 'duckrl'))
    from duckrl import env
    from grpo_small_common import install_measurement_audit
    install_measurement_audit(env, run / 'duckdb-audit')
    set_seed(0)
    core.train(run, run / 'train', arm['steps'], arm.get('train_hours', .75) if train_hours is None else train_hours, directory / 'dbs', 16, 1e-5,
               vllm_rollouts=use_vllm, verification_workers=2, vllm_probe=probe,
               pilot={**arm, 'save_steps': arm.get('save_steps', 5)})
    receipt = json.loads((run / 'grpo_training.json').read_text())
    if receipt['optimizer_steps'] != arm['steps']:
        raise RuntimeError('Arm did not reach its predeclared update count')
    target = run / 'adapter'
    if not target.exists(): shutil.copytree(run / 'train/adapter', target)
    intermediate = arm.get('intermediate_step', 5 if arm['steps'] == 10 else None)
    if intermediate is not None:
        checkpoint = run / f'train/checkpoints/checkpoint-{intermediate}'
        state = json.loads((checkpoint / 'trainer_state.json').read_text())
        if state['global_step'] != intermediate:
            raise ValueError('Wrong intermediate checkpoint')
        small = run / f'step{intermediate}-adapter'; small.mkdir(exist_ok=True)
        for name in ['adapter_config.json', 'adapter_model.safetensors']:
            shutil.copy2(checkpoint / name, small / name)
        save(run / f'step{intermediate}-receipt.json', {'optimizer_steps': intermediate, 'parent_training_steps': arm['steps'],
            'adapter_sha256': checksum(small / 'adapter_model.safetensors'), 'source': f'checkpoint-{intermediate}'})


def messages(tokenizer, row, mode, analyses):
    from grpo_common import instruction
    from grpo_explain import fit_training_prompt, bounded
    if mode == 'sql':
        result = [{'role': 'user', 'content': instruction() + '\n<sql>\n' + row['sql'] + '\n</sql>'}]
    else:
        result = fit_training_prompt(row['sql'], bounded(analyses[str(row['query_index'])]), tokenizer, COMPLETION_TOKENS, CONTEXT_LIMIT)
    ids = tokenizer.apply_chat_template(result, tokenize=True, add_generation_prompt=True,
                                        enable_thinking=False, return_dict=False)
    if len(ids) + COMPLETION_TOKENS > CONTEXT_LIMIT:
        raise ValueError('Input exceeds the frozen context budget')
    return result, ids


def generate(directory, eval_id):
    import torch
    import duckdb
    from transformers import AutoTokenizer, BitsAndBytesConfig, Qwen3_5ForCausalLM, set_seed
    from peft import PeftModel
    from blind_rewrite_pass import extract_candidate
    from grpo_vllm import tensor_hash
    config = next(e for e in EVALUATIONS if e['id'] == eval_id)
    manifest, train, validation = load_frozen(directory / 'inputs')
    contexts = directory / 'contexts'
    analyses = {r['task_id']: r['analysis'] for r in read_jsonl(contexts / 'validation_explain_analyze.jsonl')}
    analyses.update({r['task_id']: r['analysis'] for r in read_jsonl(contexts / 'train_explain_analyze.jsonl')})
    output = directory / 'evaluations' / eval_id; output.mkdir(parents=True, exist_ok=True)
    adapter = directory / 'arms' / config['adapter'] if config['adapter'] else None
    adapter_sha = checksum(adapter / 'adapter_model.safetensors') if adapter else None
    set_seed(0)
    tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION, padding_side='left')
    if tokenizer.pad_token_id is None: tokenizer.pad_token_id = tokenizer.eos_token_id
    model = Qwen3_5ForCausalLM.from_pretrained(MODEL, revision=REVISION,
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
            bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16),
        dtype=torch.bfloat16, device_map={'': 0})
    if adapter: model = PeftModel.from_pretrained(model, str(adapter), is_trainable=False)
    model.eval()
    raw_eos = model.generation_config.eos_token_id
    eos = set(raw_eos if isinstance(raw_eos, list) else [raw_eos])
    provenance = {'model': MODEL, 'revision': REVISION, 'adapter_sha256': adapter_sha,
        'input_mode': config['input_mode'], 'gpu': torch.cuda.get_device_name(0), 'quantization': 'NF4 double/BF16',
        'max_new_tokens': COMPLETION_TOKENS, 'context_limit': CONTEXT_LIMIT, 'thinking': False}
    prepared = []
    for row in validation:
        msg, ids = messages(tokenizer, row, config['input_mode'], analyses)
        prepared.append((row, msg, ids))
    frozen = ''.join(json.dumps({'query_index': r['query_index'], 'input_sha256': r['input_sha256'], 'messages': m}) + '\n' for r,m,_ in prepared)
    prompt_file = output / 'prompts.jsonl'
    if prompt_file.exists() and prompt_file.read_text() != frozen:
        raise ValueError('Saved validation prompts changed')
    prompt_file.write_text(frozen)
    provenance['validation_prompts_sha256'] = checksum(prompt_file)

    def responses(items, path, samples=1):
        records = read_jsonl(path) if path.exists() else []
        seen = {(r['query_index'], r['draw']) for r in records}
        if any(r['provenance'] != provenance for r in records): raise ValueError('Response provenance changed')
        # Greedy validation is batched by similar length, fixed at two on every arm.
        ordered = sorted(items, key=lambda x: len(x[2]))
        batches = [ordered[i:i+2] for i in range(0,len(ordered),2)] if samples == 1 else [[x] for x in ordered]
        with path.open('a') as stream, duckdb.connect() as con:
            for batch in batches:
                for draw_start in range(0, samples, 4):
                    n = min(4, samples - draw_start)
                    if all((r['query_index'], d) in seen for r,_,_ in batch for d in range(draw_start, draw_start+n)):
                        continue
                    if any((r['query_index'], d) in seen for r,_,_ in batch for d in range(draw_start, draw_start+n)):
                        raise ValueError('Partial generation batch; do not silently retry completed attempts')
                    torch.manual_seed(draw_start)
                    encoded = tokenizer.pad({'input_ids': [x[2] for x in batch]}, padding=True, return_tensors='pt').to('cuda')
                    torch.cuda.synchronize(); start = time.monotonic()
                    with torch.inference_mode():
                        generated = model.generate(**encoded, do_sample=samples > 1,
                            **({'temperature': 1.0, 'top_p': 1.0} if samples > 1 else {}),
                            num_return_sequences=n, max_new_tokens=COMPLETION_TOKENS, use_cache=True,
                            pad_token_id=tokenizer.pad_token_id)
                    torch.cuda.synchronize(); elapsed = time.monotonic() - start
                    for position, (row, msg, _) in enumerate(batch):
                        for j in range(n):
                            tokens = generated[position*n+j, encoded['input_ids'].shape[1]:].tolist()
                            end = next((k for k,t in enumerate(tokens) if t in eos), None)
                            used = tokens[:end] if end is not None else tokens
                            text = tokenizer.decode(used, skip_special_tokens=True)
                            stop = 'end_turn' if end is not None else 'max_tokens'
                            record = {'query_index': row['query_index'], 'input_sha256': row['input_sha256'],
                                'draw': draw_start+j, 'provenance': provenance, 'prompt_sha256': digest(json.dumps(msg, sort_keys=True)), 'batch_seconds': elapsed,
                                'batch_sequences': len(batch)*n, 'completion_tokens': len(used), 'text': text, 'stop': stop}
                            try:
                                candidate = extract_candidate({'stopReason': stop, 'output': {'message': {'content': [{'text': text}]}}}, con, row['sql'])
                                record.update(status='generated', candidate_sql=candidate, candidate_sha256=digest(candidate))
                            except Exception as error:
                                record.update(status='invalid_generation', error=str(error)[:1000])
                            stream.write(json.dumps(record) + '\n'); stream.flush()
                            records.append(record); seen.add((row['query_index'], draw_start+j))
                    print(eval_id, len(seen), 'saved responses', flush=True)
        return records
    records = responses(prepared, output / 'responses.jsonl')
    if len(records) != 32: raise ValueError('Incomplete validation generation')
    if eval_id == 'base-explain':
        head = []
        for row in train[:16]:
            msg, ids = messages(tokenizer, row, 'explain', analyses); head.append((row,msg,ids))
        (output / 'headroom-prompts.jsonl').write_text(''.join(json.dumps({'query_index': r['query_index'], 'messages': m}) + '\n' for r,m,_ in head))
        records = responses(head, output / 'headroom.jsonl', samples=8)
        if len(records) != 128: raise ValueError('Incomplete training-only headroom generation')
    save(output / 'generation_complete.json', {**provenance, 'queries': 32, 'status': 'complete'})


def package(directory):
    """One lightweight results archive; adapters backed up in per-arm archives."""
    part = Path('/content/grpo-small-results.zip.part')
    with zipfile.ZipFile(part, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for p in directory.rglob('*'):
            if not p.is_file() or any(k in p.parts for k in ['dbs','checkpoints','adapter','step5-adapter']): continue
            if p.suffix in ['.json','.jsonl','.log','.csv']:
                z.write(p, p.relative_to(directory))
    part.replace('/content/grpo-small-results.zip')
    for arm in ARMS:
        run = directory / 'arms' / arm['id']
        if not (run / 'adapter/adapter_model.safetensors').exists(): continue
        archive = Path('/content/grpo-small-' + arm['id'] + '-adapter.zip')
        if archive.exists(): continue
        temporary = archive.with_suffix('.zip.part')
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for folder in ['adapter','step5-adapter']:
                if (run/folder).exists():
                    for p in (run/folder).iterdir(): z.write(p, folder+'/'+p.name)
            z.write(run/'grpo_training.json', 'grpo_training.json')
        temporary.replace(archive)


def run_suite(directory, deadline):
    import datetime
    started = time.time()
    import importlib.metadata
    directory.mkdir(parents=True, exist_ok=True)
    save(directory / 'runtime.json', {'model': MODEL, 'revision': REVISION,
        'software': {name: importlib.metadata.version(name) for name in ['torch','transformers','trl','peft','duckdb','bitsandbytes','vllm']},
        'source_bundle_sha256': os.environ.get('GRPO_SMALL_SOURCE_SHA'),
        'deadline_epoch': deadline})
    kernel = Path('/content/qwen-vllm-setup-complete.json')
    if kernel.exists(): shutil.copy2(kernel, directory / 'kernel-build.json')
    run_status = {'version': VERSION, 'status': 'running', 'started_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'completed': []}
    directory.mkdir(parents=True, exist_ok=True)
    if not (directory/'inputs').exists(): shutil.copytree(BASE/'grpo/small-v1', directory/'inputs')
    load_frozen(directory/'inputs')
    def stage(name, args, soft=False):
        remaining = deadline - time.time()
        if remaining < 120: raise TimeoutError('Pilot GPU budget exhausted before next stage')
        run_status.update(stage=name); save(directory/'status.json', run_status)
        with (directory/(name+'.log')).open('a') as log:
            process = subprocess.Popen([sys.executable, '-u', __file__, *args, '--directory', str(directory)], stdout=log, stderr=subprocess.STDOUT)
            try: code = process.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                process.terminate()
                try: process.wait(10)
                except subprocess.TimeoutExpired: process.kill(); process.wait()
                raise
        if code and not soft: raise RuntimeError('Pilot stage failed: ' + name)
        if not code: run_status['completed'].append(name)
        package(directory)
        return code == 0
    try:
        stage('prepare-contexts', ['contexts'])
        backend = stage('vllm-probe', ['train-arm','--arm','vllm-probe','--vllm','--probe'], soft=True)
        run_status['training_backend'] = 'vllm_lora_sync' if backend else 'transformers_fallback'
        stage('base-sql', ['generate','--evaluation','base-sql'])
        stage('base-explain', ['generate','--evaluation','base-explain'])
        for arm in ARMS:
            stage('train-'+arm['id'], ['train-arm','--arm',arm['id'], *(['--vllm'] if backend else [])])
            for evaluation in EVALUATIONS:
                if evaluation['adapter'] and evaluation['adapter'].split('/')[0] == arm['id']:
                    stage('evaluate-'+evaluation['id'], ['generate','--evaluation',evaluation['id']])
        initial = [json.loads((directory/'arms'/a['id']/'grpo_training.json').read_text())['initial_adapter_sha256'] for a in ARMS]
        if len(set(initial)) != 1: raise ValueError('Arms did not start from identical adapter initialization')
        run_status.update(status='generation_complete', seconds=time.time()-started,
                          initial_adapter_sha256=initial[0], test_queries_used=0)
        save(directory/'status.json',run_status); package(directory)
        print('GRPO_SMALL_SUITE_COMPLETE', flush=True)
    except BaseException as error:
        run_status.update(status='needs_attention', error=f'{type(error).__name__}: {error}')
        save(directory/'status.json',run_status); package(directory)
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['contexts','train-arm','generate','run'])
    parser.add_argument('--directory',type=Path,required=True)
    parser.add_argument('--arm');parser.add_argument('--evaluation');parser.add_argument('--vllm',action='store_true');parser.add_argument('--probe',action='store_true')
    parser.add_argument('--deadline',type=float)
    args=parser.parse_args(); directory=args.directory.resolve()
    if args.action=='contexts':prepare_contexts(directory)
    elif args.action=='train-arm':train_arm(directory,args.arm,args.vllm,args.probe)
    elif args.action=='generate':generate(directory,args.evaluation)
    else:run_suite(directory,args.deadline or time.time()+4*3600)


if __name__=='__main__':main()
