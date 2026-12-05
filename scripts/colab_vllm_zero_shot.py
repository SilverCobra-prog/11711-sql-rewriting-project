"""Continue the frozen zero-shot pass with four-way vLLM continuous batching."""
import argparse
from collections import deque
import fcntl
import importlib.metadata
import inspect
import json
from pathlib import Path
import signal
import time

import duckdb

from benchmark_duckdb import checksum
from blind_rewrite_pass import digest, extract_candidate, export_candidates
from colab_zero_shot import EXPERIMENT, MODEL, REVISION, now, publish, validate_record
from query_diagnostics import save
from sagemaker_zero_shot import prepare


def encode_prompt(tokenizer, row):
    ids = tokenizer.apply_chat_template(row['request']['messages'], tokenize=True,
        add_generation_prompt=True, enable_thinking=False, return_dict=False)
    if not isinstance(ids, list) or not all(isinstance(token, int) for token in ids):
        raise ValueError('Tokenizer must return a flat token-ID list')
    if len(ids) + 8192 > 32768: raise ValueError('Full SQL prompt exceeds context budget')
    return ids


def dispatch(engine, pending, on_start, on_finish, concurrency, stopping=lambda: False):
    """Admit each input once, retaining finished outputs immediately, bounded by slots."""
    queue = deque(pending); active = {}; admitted = set()
    while active or (queue and not stopping()):
        while queue and len(active) < concurrency and not stopping():
            row, token_ids = queue.popleft(); key = row['request_key']
            if key in admitted: raise ValueError('Duplicate admitted request')
            admitted.add(key)
            on_start(row)
            active[key] = row
            engine.add_request(key, {'prompt_token_ids': token_ids}, engine._zero_shot_sampling)
        for output in engine.step():
            if not output.finished: continue
            if output.request_id not in active: raise ValueError('Unexpected completed request')
            row = active.pop(output.request_id)
            on_finish(row, output)
    return bool(queue)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-dir', type=Path, required=True)
    parser.add_argument('--concurrency', type=int, default=4)
    parser.add_argument('--limit', type=int, help='Optional number of NEXT first-pass attempts; saved candidates remain retained')
    parser.add_argument('--enforce-eager', action='store_true')
    parser.add_argument('--few-shot', action='store_true', help='Use the separate frozen three-shot protocol')
    parser.add_argument('--grpo', action='store_true', help='Serve the merged GRPO-trained weights (colab_grpo.py)')
    args = parser.parse_args()
    if args.few_shot and args.grpo: parser.error('Choose one experiment protocol')
    if args.grpo:
        import colab_grpo as experiment_protocol
    elif args.few_shot:
        import colab_few_shot as experiment_protocol
    else:
        import colab_zero_shot as experiment_protocol
    prepare = experiment_protocol.prepare
    publish = experiment_protocol.publish
    validate_record = experiment_protocol.validate_record
    experiment = experiment_protocol.EXPERIMENT
    record_extra = getattr(experiment_protocol, 'record_extra', None)
    if not 1 <= args.concurrency <= 4: parser.error('This run is bounded to four concurrent requests')
    run = args.work_dir.resolve(); run.mkdir(parents=True, exist_ok=True)
    lock = (run / 'vllm.lock').open('a'); fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    inputs, requests, prepared = prepare(run)
    protocol = json.loads((run / 'colab_protocol.json').read_text())
    if protocol.get('experiment') != experiment or protocol.get('quantization') != 'bitsandbytes-nf4-double-quant':
        raise ValueError('Existing experiment does not match the NF4 protocol')
    if protocol.get('test_manifest_sha256') != prepared['test_manifest_sha256']:
        raise ValueError('Frozen test population differs')
    records = {p.stem: json.loads(p.read_text()) for p in (run / 'responses').glob('*.json')}
    for row in requests:
        if row['request_key'] in records: validate_record(row, records[row['request_key']])
    pending = [r for r in requests if r['request_key'] not in records]
    if not pending:
        if publish(run, requests, records): save(run / 'generation_complete.json', {'phase': 'complete', **protocol})
        return
    # Import optimized kernels before engine startup. No actual test prompt is
    # sent to the model until the full model/context/engine preflight succeeds.
    import torch
    from causal_conv1d import causal_conv1d_fn, causal_conv1d_update
    from fla.ops.gated_delta_rule import chunk_gated_delta_rule, fused_recurrent_gated_delta_rule
    from transformers import AutoTokenizer
    from vllm import EngineArgs, LLMEngine, SamplingParams
    import vllm_bnb_plugin.bitsandbytes_loader as loader
    loader_source = ''.join(inspect.getsource(loader.BitsAndBytesModelLoader._unquantized_generator).split())
    if 'compress_statistics=True' not in loader_source or 'quant_type="nf4"' not in loader_source:
        raise ValueError('In-flight loader does not match the requested double-quantized NF4 format')
    tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION)
    # Weights to serve; the GRPO protocol substitutes its merged checkpoint. Prompts are
    # always rendered with the released tokenizer, so inputs stay identical across runs.
    weights, weights_revision = experiment_protocol.engine_model(run) if hasattr(
        experiment_protocol, 'engine_model') else (MODEL, REVISION)
    rendered = {}
    for row in pending:
        ids = encode_prompt(tokenizer, row)
        rendered[row['request_key']] = ids
    pending.sort(key=lambda r: (len(rendered[r['request_key']]), r['request_key']))
    if args.limit is not None:
        if args.limit < 1: parser.error('--limit must be positive')
        pending = pending[:args.limit]
    versions = {name: importlib.metadata.version(name) for name in
        ('vllm', 'vllm-bnb-plugin', 'torch', 'transformers', 'bitsandbytes', 'flash-linear-attention', 'fla-core', 'causal-conv1d', 'duckdb')}
    session = {'started_utc': now(), 'gpu': torch.cuda.get_device_name(0), 'engine': 'vllm',
        'runtime_variant': 'vllm-nf4-fast-kernels-continuous-batch4', 'max_concurrency': args.concurrency,
        'software': versions, 'runner_sha256': checksum(Path(__file__)),
        'loader_source_sha256': digest(loader_source), 'dtype': 'float16', 'weights': weights,
        'quantization': 'nf4', 'double_quantization': True, 'max_model_len': 32768,
        'max_num_batched_tokens': 4096, 'enforce_eager': args.enforce_eager,
        'scheduling': 'Ascending full prompt token count, next input admitted as a slot frees',
        'timing': 'generation_ms is individual request latency under concurrency; throughput is separately measured'}
    save(run / ('vllm-session-' + str(time.time_ns()) + '.json'), session)
    engine = LLMEngine.from_engine_args(EngineArgs(model=weights, revision=weights_revision,
        tokenizer=MODEL, tokenizer_revision=REVISION, dtype='float16', quantization='bitsandbytes', load_format='bitsandbytes',
        language_model_only=True, max_model_len=32768, max_num_seqs=args.concurrency,
        max_num_batched_tokens=4096, gpu_memory_utilization=0.90, seed=0,
        enforce_eager=args.enforce_eager, enable_chunked_prefill=True))
    engine._zero_shot_sampling = SamplingParams(n=1, temperature=0.0, max_tokens=8192, seed=0)
    stopping = [False]
    signal.signal(signal.SIGINT, lambda *_: stopping.__setitem__(0, True))
    signal.signal(signal.SIGTERM, lambda *_: stopping.__setitem__(0, True))
    started = {}; by_key = {}
    for row in inputs: by_key.setdefault(row['request_key'], []).append(row['query_index'])
    start_time = time.perf_counter(); finished = [0]
    def begin(row):
        key = row['request_key']; started[key] = time.perf_counter()
        record = {'request_key': key, 'input_sha256': row['input_sha256'], 'model_id': MODEL,
            'model_revision': REVISION, 'experiment': experiment, 'shot_count': prepared['shot_count'], 'rewrite_attempt': 1,
            'received_utc': now(), 'session': session, 'status': 'generation_interrupted',
            'error': 'Attempt admitted; completed response not yet saved',
            'prompt_token_ids_sha256': digest(json.dumps(rendered[key]))}
        if args.few_shot:
            record['examples_sha256'] = prepared['examples_sha256']
        if record_extra is not None:
            record.update(record_extra(prepared))
        save(run / 'responses' / (key + '.json'), record); records[key] = record
    def finish(row, output):
        key = row['request_key']; record = records[key]
        if len(output.outputs) != 1: raise ValueError('Expected exactly one candidate')
        answer = output.outputs[0]
        record['response'] = {'content': answer.text, 'finish_reason': answer.finish_reason,
            'stop_reason': answer.stop_reason, 'usage': {'prompt_tokens': len(rendered[key]),
            'completion_tokens': len(answer.token_ids)}}
        record['generation_ms'] = (time.perf_counter() - started[key]) * 1000
        try:
            with duckdb.connect() as con:
                sql = extract_candidate({'stopReason': 'end_turn' if answer.finish_reason == 'stop' else answer.finish_reason,
                    'output': {'message': {'content': [{'text': answer.text}]}}}, con, row['input_sql'])
            record.update(status='generated', candidate_sql=sql, candidate_sha256=digest(sql))
            record.pop('error', None)
            for index in by_key[key]:
                path = run / 'sql' / f'{index:06d}.sql'; path.parent.mkdir(exist_ok=True); path.write_text(sql)
        except (ValueError, duckdb.Error) as error:
            record.update(status='invalid_generation', error=str(error))
        save(run / 'responses' / (key + '.json'), record)
        finished[0] += 1
        publish(run, requests, records, export=False)
        save(run / 'vllm-throughput.json', {'finished_in_session': finished[0],
            'wall_seconds': time.perf_counter() - start_time, 'max_concurrency': args.concurrency,
            'updated_utc': now()})
    try:
        dispatch(engine, [(r, rendered[r['request_key']]) for r in pending], begin, finish,
                 args.concurrency, lambda: stopping[0])
    except Exception as error:
        # Persisted admission records prevent accidental regeneration on resume.
        save(run / 'vllm-runtime-error.json', {'error': str(error), 'updated_utc': now()})
        raise
    finally: export_candidates(run)
    if publish(run, requests, records): save(run / 'generation_complete.json', {'phase': 'complete', **protocol})


if __name__ == '__main__': main()
