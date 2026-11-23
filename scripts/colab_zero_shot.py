"""Test-only Qwen3.5-9B NF4 generation on Colab; import outputs for local evaluation."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import importlib.metadata
import json
from pathlib import Path
import shutil
import time

import duckdb

from benchmark_duckdb import BASE, checksum
from blind_rewrite_pass import digest, extract_candidate, export_candidates, read_jsonl
from query_diagnostics import save
from sagemaker_zero_shot import MODEL, REVISION, prepare

EXPERIMENT = 'qwen35-9b-colab-nf4-test-v1'


def now():
    return datetime.now(timezone.utc).isoformat()


def validate_record(row, record):
    if (record.get('request_key') != row['request_key'] or
            record.get('input_sha256') != row['input_sha256'] or
            record.get('model_id') != MODEL or record.get('model_revision') != REVISION or
            record.get('experiment') != EXPERIMENT):
        raise ValueError('Response provenance differs from this experiment')
    if record.get('status') == 'generated' and digest(record['candidate_sql']) != record['candidate_sha256']:
        raise ValueError('Saved SQL checksum changed')


def publish(run, requests, records=None, export=True):
    outcomes = Counter()
    for row in requests:
        path = run / 'responses' / (row['request_key'] + '.json')
        if records is not None or path.exists():
            record = records.get(row['request_key']) if records is not None else json.loads(path.read_text())
            if record is None: continue
            validate_record(row, record)
            outcomes[record['status']] += 1
    progress = {'experiment': EXPERIMENT, 'updated_utc': now(), 'queries': 1121,
                'unique_requests': len(requests), 'saved_requests': sum(outcomes.values()),
                'outcomes': dict(outcomes)}
    save(run / 'generation_progress.json', progress)
    print(json.dumps(progress), flush=True)
    if export: export_candidates(run)
    return sum(outcomes.values()) == len(requests)


def generate(run, limit=None):
    # Imports are lazy: importing saved results needs no GPU packages.
    import torch
    from transformers import AutoTokenizer, BitsAndBytesConfig, Qwen3_5ForCausalLM
    if not torch.cuda.is_available():
        raise ValueError('Select a Colab GPU runtime before running this cell')
    inputs, requests, prepared = prepare(run)
    protocol = {'experiment': EXPERIMENT, 'model_id': MODEL, 'model_revision': REVISION,
                'quantization': 'bitsandbytes-nf4-double-quant', 'compute_dtype': 'float16',
                'shot_count': 0, 'rewrite_attempt': 1, 'max_new_tokens': 8192,
                'context_limit': 32768, 'test_manifest_sha256': prepared['test_manifest_sha256']}
    config = run / 'colab_protocol.json'
    if config.exists() and json.loads(config.read_text()) != protocol:
        raise ValueError('Existing run uses a different protocol; choose a new directory')
    save(config, protocol)
    tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION)
    def tokenize(row):
        return tokenizer.apply_chat_template(row['request']['messages'], tokenize=True,
            add_generation_prompt=True, enable_thinking=False, return_dict=True,
            return_tensors='pt')
    # Validate every FULL prompt. Never truncate SQL to make a long case fit.
    lengths = [tokenize(row)['input_ids'].shape[-1] for row in requests]
    if max(lengths) + 8192 > 32768:
        raise ValueError('A full prompt exceeds the fixed context budget')
    save(run / 'tokenizer_validation.json', {'max_prompt_tokens': max(lengths),
         'max_output_tokens': 8192, 'context_limit': 32768, 'truncation': False})
    versions = {name: importlib.metadata.version(name) for name in
                ('torch', 'transformers', 'accelerate', 'bitsandbytes', 'duckdb')}
    # Do not silently mix software versions across resumed candidates.
    software = run / 'software.json'
    if software.exists() and json.loads(software.read_text()) != versions:
        raise ValueError('Software versions changed. Reinstall the versions in software.json to resume')
    save(software, versions)
    pending = [r for r in requests if not (run / 'responses' / (r['request_key'] + '.json')).exists()]
    records = {p.stem: json.loads(p.read_text()) for p in (run / 'responses').glob('*.json')}
    by_key = {}
    for row in inputs: by_key.setdefault(row['request_key'], []).append(row['query_index'])
    publish(run, requests, records, export=False)
    if limit is not None: pending = pending[:limit]
    if not pending:
        if publish(run, requests): save(run / 'generation_complete.json', {'phase': 'complete', **protocol})
        return
    torch.manual_seed(0)
    model = Qwen3_5ForCausalLM.from_pretrained(MODEL, revision=REVISION,
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
            bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.float16),
        torch_dtype=torch.float16, device_map={'': 0}, attn_implementation='sdpa').eval()
    session = {'started_utc': now(), 'gpu': torch.cuda.get_device_name(0),
               'gpu_bytes': torch.cuda.get_device_properties(0).total_memory, 'software': versions}
    save(run / ('session-' + str(time.time_ns()) + '.json'), session)
    for row in pending:
        path = run / 'responses' / (row['request_key'] + '.json')
        record = {'request_key': row['request_key'], 'input_sha256': row['input_sha256'],
                  'model_id': MODEL, 'model_revision': REVISION, 'experiment': EXPERIMENT,
                  'shot_count': 0, 'rewrite_attempt': 1, 'received_utc': now(),
                  'status': 'generation_interrupted', 'error': 'Attempt started; no completed output was saved',
                  'session': session}
        # Persist intent first. A disconnect must not silently regenerate a candidate.
        save(path, record)
        start = time.perf_counter(); fatal = False
        try:
            encoded = {k: v.to('cuda') for k, v in tokenize(row).items()}
            prompt_len = encoded['input_ids'].shape[-1]
            with torch.inference_mode():
                output = model.generate(**encoded, max_new_tokens=8192, do_sample=False,
                    use_cache=True, logits_to_keep=1, pad_token_id=tokenizer.eos_token_id)
            torch.cuda.synchronize()
            tokens = output[0, prompt_len:].tolist()
            del output, encoded
            text = tokenizer.decode(tokens, skip_special_tokens=True)
            eos = model.generation_config.eos_token_id
            eos = eos if isinstance(eos, list) else [eos]
            finished = bool(tokens and tokens[-1] in eos)
            record['response'] = {'content': text, 'finish_reason': 'stop' if finished else 'length',
                'usage': {'prompt_tokens': prompt_len, 'completion_tokens': len(tokens)}}
            with duckdb.connect() as con:
                sql = extract_candidate({'stopReason': 'end_turn' if finished else 'max_tokens',
                    'output': {'message': {'content': [{'text': text}]}}}, con, row['input_sql'])
            record.update(status='generated', candidate_sql=sql, candidate_sha256=digest(sql))
            record.pop('error', None)
            for index in by_key[row['request_key']]:
                sql_path = run / 'sql' / f'{index:06d}.sql'
                sql_path.parent.mkdir(exist_ok=True); sql_path.write_text(sql)
        except (ValueError, duckdb.Error) as error:
            record.update(status='invalid_generation', error=str(error))
        except RuntimeError as error:
            record.update(status='generation_error', error=str(error)); fatal = True
        finally:
            record['generation_ms'] = (time.perf_counter() - start) * 1000
            save(path, record)
        records[row['request_key']] = record
        complete = publish(run, requests, records, export=False)
        if fatal:
            export_candidates(run)
            raise RuntimeError('GPU generation failed; saved outcome retained, no automatic retry')
    export_candidates(run)
    if complete: save(run / 'generation_complete.json', {'phase': 'complete', **protocol})


def import_results(source, run):
    # Rebuild portable execution paths for THIS laptop and verify frozen inputs.
    if source.resolve() == run.resolve(): raise ValueError('Source and destination must differ')
    inputs, requests, prepared = prepare(run)
    protocol = json.loads((source / 'colab_protocol.json').read_text())
    if protocol.get('experiment') != EXPERIMENT or protocol.get('test_manifest_sha256') != prepared['test_manifest_sha256']:
        raise ValueError('Wrong imported experiment or test population')
    imported = {r['request_key']: r for r in read_jsonl(source / 'requests.jsonl')}
    if imported != {r['request_key']: r for r in requests}:
        raise ValueError('Imported prompts differ')
    for row in requests:
        path = source / 'responses' / (row['request_key'] + '.json')
        if not path.exists(): continue
        record = json.loads(path.read_text()); validate_record(row, record)
        destination = run / 'responses' / path.name
        if destination.exists() and checksum(destination) != checksum(path):
            raise ValueError('Refusing to replace an earlier saved response')
        shutil.copy2(path, destination)
    for name in ('colab_protocol.json', 'software.json', 'tokenizer_validation.json'):
        if (source / name).exists(): shutil.copy2(source / name, run / name)
    if publish(run, requests):
        save(run / 'generation_complete.json', {'phase': 'complete', **protocol})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['generate', 'import'])
    parser.add_argument('--work-dir', type=Path, default=BASE / 'results' / EXPERIMENT)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--limit', type=int, help='Retain this many next first-pass responses, then stop')
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1: parser.error('--limit must be positive')
    if args.action == 'import':
        if not args.source: parser.error('import requires --source')
        import_results(args.source, args.work_dir.resolve())
    else: generate(args.work_dir.resolve(), args.limit)


if __name__ == '__main__': main()
