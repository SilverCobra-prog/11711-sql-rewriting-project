# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3", "boto3>=1.40", "botocore[crt]>=1.40", "tokenizers>=0.22"]
# ///
"""One frozen zero-shot candidate per held-out SQL input on temporary SageMaker GPUs."""
import argparse
import codecs
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import fcntl
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time
import urllib.request

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
import duckdb

from benchmark_duckdb import BASE, ROOT, checksum
from blind_rewrite_pass import INSTRUCTION, digest, read_jsonl, extract_candidate, export_candidates
from query_diagnostics import save

MODEL = 'Qwen/Qwen3.5-9B'
REVISION = 'c202236235762e1c871ad0ccb60c8ee5ba337b9a'
ACCOUNT = '617847241307'
BUCKET = 'sql-rewriting-data-617847241307-use2-20261122'
PREFIX = 'datasets/v1/experiments/qwen35-9b-zero-shot-test-v1/'
IMAGE = '763104351884.dkr.ecr.us-east-2.amazonaws.com/vllm@sha256:329cb656349290257f958e9526af45c3bb28575dd4873af03e4cdb0264182b51'
PUBLIC = BASE / 'qwen35_9b_zero_shot.status.json'


def request_for(sql):
    return {'model': MODEL, 'messages': [{'role': 'user', 'content': INSTRUCTION + '\n<sql>\n' + sql + '\n</sql>'}],
            'temperature': 0.0, 'max_tokens': 8192, 'seed': 0,
            'chat_template_kwargs': {'enable_thinking': False},
            'stream': True, 'stream_options': {'include_usage': True}}


def prepare(run):
    split = BASE / 'splits/v1'
    meta = json.loads((split / 'summary.json').read_text())
    tests = read_jsonl(split / 'test.jsonl')
    if checksum(split / 'test.jsonl') != meta['manifest_sha256']['test.jsonl']:
        raise ValueError('Frozen test manifest changed')
    if Counter(r['split'] for r in tests) != {'id_test': 550, 'ood_test': 571}:
        raise ValueError('Expected the frozen 1,121-case test population')
    if checksum(split / 'execution_tasks.jsonl') != meta['manifest_sha256']['execution_tasks.jsonl']:
        raise ValueError('Frozen task manifest changed')
    tasks = {r['query_index']: r for r in read_jsonl(split / 'execution_tasks.jsonl')}
    run.mkdir(parents=True, exist_ok=True)
    inputs, requests = [], {}
    for row in tests:
        sql = row['sql']
        if digest(sql) != row['input_sha256'] or checksum(BASE / row['source_path']) != row['source_sha256']:
            raise ValueError('Frozen input changed')
        body = request_for(sql)
        key = digest(json.dumps({'revision': REVISION, 'body': body}, sort_keys=True))
        task = dict(tasks[row['query_index']])
        if task['database'] != ':memory:': task['database'] = str(BASE / task['database'])
        task.update(sql=sql, source_sql=(BASE / row['source_path']).read_text(),
                    executed_path=str(run / 'original-inputs' / f'{row["query_index"]:06d}.sql'))
        inputs.append({'query_index': row['query_index'], 'dataset': row['dataset'], 'query_id': row['query_id'],
                       'role': 'original', 'split': row['split'], 'request_key': key,
                       'input_sha256': row['input_sha256'], 'input_sql': sql, 'task': task,
                       'compatibility_notes': []})
        requests.setdefault(key, {'request_key': key, 'input_sql': sql, 'input_sha256': digest(sql), 'request': body})
    for name, rows in [('inputs.jsonl', inputs), ('requests.jsonl', requests.values())]:
        target = run / name
        content = ''.join(json.dumps(r) + '\n' for r in rows)
        if target.exists() and target.read_text() != content:
            raise ValueError('Existing prepared inputs differ: ' + name)
        target.write_text(content)
    receipt = {'queries': len(inputs), 'unique_model_requests': len(requests), 'model_id': MODEL,
               'model_revision': REVISION, 'shot_count': 0, 'candidates_per_query': 1,
               'test_manifest_sha256': checksum(split / 'test.jsonl'), 'instruction_sha256': digest(INSTRUCTION),
               'catalog_sha256': meta['source_catalog_sha256'],
               **{n + '_sha256': checksum(run / n) for n in ('inputs.jsonl', 'requests.jsonl')}}
    save(run / 'prepare.json', receipt)
    (run / 'responses').mkdir(exist_ok=True)
    return inputs, list(requests.values()), receipt


def validate_context(run, requests):
    from tokenizers import Tokenizer
    path = run / 'tokenizer.json'
    if not path.exists():
        with urllib.request.urlopen(f'https://huggingface.co/{MODEL}/resolve/{REVISION}/tokenizer.json', timeout=60) as source:
            path.write_bytes(source.read())
    tokenizer = Tokenizer.from_file(str(path))
    counts = [len(tokenizer.encode(r['request']['messages'][0]['content'], add_special_tokens=False).ids) for r in requests]
    receipt = {'max_content_tokens': max(counts), 'wrapper_allowance_tokens': 128, 'max_output_tokens': 8192,
               'max_model_len': 32768, 'tokenizer_sha256': checksum(path),
               'all_fit_with_allowance': max(counts) + 128 + 8192 <= 32768}
    save(run / 'tokenizer_validation.json', receipt)
    if not receipt['all_fit_with_allowance']: raise ValueError('Full prompts exceed serving context; no cloud instance launched')
    return receipt


def parse_stream(events):
    decoder = codecs.getincrementaldecoder('utf-8')()
    buffer, text_parts, chunks = '', [], []
    usage, reason, error = {}, None, None
    def line(value):
        nonlocal usage, reason, error
        if not value.startswith('data:'): return
        data = value[5:].strip()
        if not data or data == '[DONE]': return
        chunk = json.loads(data); chunks.append(chunk)
        if chunk.get('error'): error = chunk['error']
        if chunk.get('usage'): usage = chunk['usage']
        for choice in chunk.get('choices', []):
            if choice.get('index', 0) != 0: continue
            delta = choice.get('delta', {})
            if delta.get('content'): text_parts.append(delta['content'])
            if delta.get('tool_calls'): error = 'Unexpected tool call'
            if choice.get('finish_reason'): reason = choice['finish_reason']
    try:
        for event in events:
            if 'PayloadPart' not in event:
                error = event; break
            buffer += decoder.decode(event['PayloadPart']['Bytes'])
            while '\n' in buffer:
                value, buffer = buffer.split('\n', 1); line(value.rstrip('\r'))
    except (BotoCoreError, OSError) as exc:
        error = str(exc)
    buffer += decoder.decode(b'', final=True)
    if buffer.strip(): line(buffer.strip())
    return {'content': ''.join(text_parts), 'finish_reason': reason, 'usage': usage,
            'events': chunks, 'stream_error': error}


def ensure_role(iam, name, service, policy):
    condition = {'StringEquals': {'aws:SourceAccount': ACCOUNT}}
    if service == 'scheduler.amazonaws.com':
        condition['ArnEquals'] = {'aws:SourceArn': f'arn:aws:scheduler:us-east-2:{ACCOUNT}:schedule-group/default'}
    else:
        condition['ArnLike'] = {'aws:SourceArn': f'arn:aws:sagemaker:us-east-2:{ACCOUNT}:*'}
    trust = {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow', 'Principal': {'Service': service},
              'Action': 'sts:AssumeRole', 'Condition': condition}]}
    try: role = iam.get_role(RoleName=name)['Role']
    except iam.exceptions.NoSuchEntityException:
        role = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust),
            Tags=[{'Key': 'Project', 'Value': 'sql-rewriting-zero-shot'}])['Role']
    else:
        tags = {t['Key']: t['Value'] for t in role.get('Tags', [])}
        if tags.get('Project') != 'sql-rewriting-zero-shot':
            raise ValueError('Refusing to modify an unrelated IAM role: ' + name)
        if role['AssumeRolePolicyDocument'] != trust: raise ValueError('Existing role trust changed')
    iam.put_role_policy(RoleName=name, PolicyName='ZeroShotScopedAccess', PolicyDocument=json.dumps(policy))
    return role['Arn']


def deploy(session, run, instance, replicas, hours):
    sm = session.client('sagemaker'); iam = session.client('iam'); scheduler = session.client('scheduler')
    identity = session.client('sts').get_caller_identity()
    if identity['Account'] != ACCOUNT: raise ValueError('Wrong AWS account')
    image = session.client('ecr').describe_images(registryId='763104351884', repositoryName='vllm',
                    imageIds=[{'imageDigest': IMAGE.split('@')[1]}])['imageDetails']
    if not image: raise ValueError('Pinned container missing')
    name = 'qwen35-9b-zs-' + datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')
    endpoint_arn = f'arn:aws:sagemaker:us-east-2:{ACCOUNT}:endpoint/{name}'
    model_policy = {'Version': '2012-10-17', 'Statement': [
        {'Effect': 'Allow', 'Action': 'ecr:GetAuthorizationToken', 'Resource': '*'},
        {'Effect': 'Allow', 'Action': ['ecr:BatchGetImage', 'ecr:GetDownloadUrlForLayer', 'ecr:BatchCheckLayerAvailability'],
         'Resource': 'arn:aws:ecr:us-east-2:763104351884:repository/vllm'},
        {'Effect': 'Allow', 'Action': ['logs:CreateLogGroup', 'logs:CreateLogStream', 'logs:PutLogEvents', 'logs:DescribeLogStreams'],
         'Resource': f'arn:aws:logs:us-east-2:{ACCOUNT}:log-group:/aws/sagemaker/Endpoints/qwen35-9b-zs-*'}]}
    role = ensure_role(iam, 'Qwen35ZeroShotSageMakerRole', 'sagemaker.amazonaws.com', model_policy)
    cleanup_policy = {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow',
        'Action': 'sagemaker:DeleteEndpoint', 'Resource': f'arn:aws:sagemaker:us-east-2:{ACCOUNT}:endpoint/qwen35-9b-zs-*'}]}
    cleanup_role = ensure_role(iam, 'Qwen35ZeroShotCleanupRole', 'scheduler.amazonaws.com', cleanup_policy)
    deadline = datetime.now(timezone.utc) + timedelta(hours=hours)
    gpus_per_instance = 4 if instance == 'ml.g6.12xlarge' else 1
    endpoint_instances = replicas // gpus_per_instance
    env = {'SM_VLLM_MODEL': MODEL, 'SM_VLLM_REVISION': REVISION, 'SM_VLLM_TOKENIZER_REVISION': REVISION,
           'SM_VLLM_DTYPE': 'bfloat16', 'SM_VLLM_TENSOR_PARALLEL_SIZE': '1',
           'SM_VLLM_DATA_PARALLEL_SIZE': str(gpus_per_instance),
           'SM_VLLM_MAX_MODEL_LEN': '32768', 'SM_VLLM_MAX_NUM_SEQS': '2',
           'SM_VLLM_MAX_NUM_BATCHED_TOKENS': '2048', 'SM_VLLM_GPU_MEMORY_UTILIZATION': '0.94',
           'SM_VLLM_ENFORCE_EAGER': 'true', 'SM_VLLM_LIMIT_MM_PER_PROMPT': '{"image":0,"video":0}',
           'HF_HUB_DISABLE_TELEMETRY': '1'}
    receipt = {'endpoint': name, 'model_name': name, 'config_name': name, 'schedule_name': name,
               'model_id': MODEL, 'model_revision': REVISION, 'image': IMAGE, 'environment': env,
               'instance': instance, 'target_replicas': endpoint_instances, 'target_gpu_count': replicas,
               'gpus_per_instance': gpus_per_instance, 'deadline_utc': deadline.isoformat(),
               'role_arn': role, 'cleanup_role_arn': cleanup_role, 'initial_replicas': 1}
    save(run / 'deployment.json', receipt)
    # Install the cloud-side shutdown before provisioning billed GPU instances.
    time.sleep(10)  # IAM propagation; no compute is running yet.
    scheduler.create_schedule(Name=name, GroupName='default',
        ScheduleExpression='at(' + deadline.strftime('%Y-%m-%dT%H:%M:%S') + ')',
        ScheduleExpressionTimezone='UTC', FlexibleTimeWindow={'Mode': 'OFF'}, ActionAfterCompletion='DELETE',
        Target={'Arn': 'arn:aws:scheduler:::aws-sdk:sagemaker:deleteEndpoint', 'RoleArn': cleanup_role,
                'Input': json.dumps({'EndpointName': name}),
                'RetryPolicy': {'MaximumEventAgeInSeconds': 3600, 'MaximumRetryAttempts': 3}})
    sm.create_model(ModelName=name, ExecutionRoleArn=role, PrimaryContainer={'Image': IMAGE, 'Environment': env},
                    Tags=[{'Key': 'Project', 'Value': 'sql-rewriting-zero-shot'}])
    sm.create_endpoint_config(EndpointConfigName=name, ProductionVariants=[{
        'VariantName': 'AllTraffic', 'ModelName': name, 'InstanceType': instance, 'InitialInstanceCount': 1,
        'InitialVariantWeight': 1.0, 'ContainerStartupHealthCheckTimeoutInSeconds': 1800,
        'ModelDataDownloadTimeoutInSeconds': 1800, 'InferenceAmiVersion': 'al2023-ami-sagemaker-inference-gpu-4-1'}])
    sm.create_endpoint(EndpointName=name, EndpointConfigName=name,
                       Tags=[{'Key': 'Project', 'Value': 'sql-rewriting-zero-shot'}])
    return receipt


def wait_ready(sm, receipt, replicas=1, stopped=None):
    deadline = datetime.fromisoformat(receipt['deadline_utc']) - timedelta(minutes=10)
    while datetime.now(timezone.utc) < deadline:
        if stopped is not None and stopped.is_set(): raise InterruptedError('Cloud generation interrupted')
        state = sm.describe_endpoint(EndpointName=receipt['endpoint'])
        status = state['EndpointStatus']; print('Endpoint:', status, flush=True)
        if status == 'Failed': raise RuntimeError(state.get('FailureReason', 'Endpoint failed'))
        if status == 'InService' and sum(v.get('CurrentInstanceCount', 0) for v in state['ProductionVariants']) == replicas:
            return state
        time.sleep(15)
    raise TimeoutError('Cloud runtime deadline reached')


def cleanup(session, run):
    path = run / 'deployment.json'
    if not path.exists(): return
    receipt = json.loads(path.read_text()); sm = session.client('sagemaker'); name = receipt['endpoint']
    try: state = sm.describe_endpoint(EndpointName=name)
    except sm.exceptions.ClientError as e:
        if 'Could not find' not in str(e): raise
        state = None
    if state and state['EndpointStatus'] != 'Deleting':
        for _ in range(180):
            try:
                state = sm.describe_endpoint(EndpointName=name)
                save(run / 'cleanup-endpoint-state.json', state)
                sm.delete_endpoint(EndpointName=name); break
            except ClientError as error:
                if 'Cannot update in-progress endpoint' not in str(error): raise
                print('Waiting for provisioning to become deletable:', name, flush=True); time.sleep(10)
        else: raise RuntimeError('Endpoint still provisioning; automatic cleanup schedule retained')
    if state:
        for _ in range(40):
            time.sleep(10)
            try: sm.describe_endpoint(EndpointName=name)
            except sm.exceptions.ClientError as e:
                if 'Could not find' not in str(e): raise
                break
        else: raise RuntimeError('Endpoint deletion pending; cloud-side cleanup schedule retained')
    for operation, parameter in [(sm.delete_endpoint_config, 'EndpointConfigName'), (sm.delete_model, 'ModelName')]:
        try: operation(**{parameter: name})
        except ClientError as e:
            if 'Could not find' not in str(e): raise
    try: session.client('scheduler').delete_schedule(Name=receipt['schedule_name'], GroupName='default')
    except session.client('scheduler').exceptions.ResourceNotFoundException: pass
    save(run / 'cleanup.json', {'endpoint': name, 'endpoint_deleted': True, 'completed_utc': datetime.now(timezone.utc).isoformat()})


def generate(session, run, inputs, requests, receipt, stopped):
    client = session.client('sagemaker-runtime', config=Config(
        retries={'total_max_attempts': 1, 'mode': 'standard'}, connect_timeout=15, read_timeout=600,
        max_pool_connections=12))
    s3 = session.client('s3')
    def upload(path, key):
        s3.upload_file(str(path), BUCKET, PREFIX + key, ExtraArgs={'ServerSideEncryption': 'AES256'})
    for name in ('inputs.jsonl', 'requests.jsonl', 'prepare.json', 'deployment.json', 'tokenizer_validation.json'):
        upload(run / name, name)
    by_key = {}
    for row in inputs: by_key.setdefault(row['request_key'], []).append(row)
    def produce(row):
        key = row['request_key']; path = run / 'responses' / (key + '.json')
        if path.exists(): return json.loads(path.read_text())
        start = time.perf_counter()
        record = {'request_key': key, 'model_id': MODEL, 'model_revision': REVISION,
                  'input_sha256': row['input_sha256'], 'endpoint': receipt['endpoint'],
                  'shot_count': 0, 'received_utc': datetime.now(timezone.utc).isoformat()}
        try:
            response = client.invoke_endpoint_with_response_stream(EndpointName=receipt['endpoint'],
                ContentType='application/json', Body=json.dumps(row['request']).encode(), InferenceId=key)
            try: output = parse_stream(response['Body'])
            finally: response['Body'].close()
            record['response'] = output
            normalized = {'stopReason': 'end_turn' if output['finish_reason'] == 'stop' else output['finish_reason'],
                'output': {'message': {'content': [{'text': output['content']}]}}}
            if output['stream_error']: raise ValueError('Incomplete stream: ' + str(output['stream_error']))
            with duckdb.connect() as con:
                candidate = extract_candidate(normalized, con, row['input_sql'])
            record.update(status='generated', candidate_sql=candidate, candidate_sha256=digest(candidate))
        except (ValueError, duckdb.Error) as error:
            record.update(status='invalid_generation', error=str(error))
        except (ClientError, BotoCoreError) as error:
            record.update(status='generation_error', error=str(error))
        record['generation_ms'] = (time.perf_counter() - start) * 1000
        save(path, record); upload(path, 'responses/' + path.name)
        if record['status'] == 'generated':
            for original in by_key[key]:
                sql_path = run / 'sql' / f'{original["query_index"]:06d}.sql'
                sql_path.parent.mkdir(exist_ok=True); sql_path.write_text(record['candidate_sql'])
                upload(sql_path, 'sql/' + sql_path.name)
        return record
    def publish(phase):
        responses = {p.stem: json.loads(p.read_text()) for p in (run / 'responses').glob('*.json')}
        summary = {'status': phase, 'queries': len(inputs), 'unique_requests': len(requests),
            'completed_requests': len(responses), 'outcomes': dict(Counter(r['status'] for r in responses.values())),
            'model_id': MODEL, 'revision': REVISION, 's3_uri': f's3://{BUCKET}/{PREFIX}',
            'endpoint': receipt['endpoint'], 'updated_utc': datetime.now(timezone.utc).isoformat()}
        save(PUBLIC, summary); save(run / 'generation_progress.json', summary)
        upload(run / 'generation_progress.json', 'generation_progress.json')
        print(json.dumps(summary), flush=True)
    pending = [r for r in requests if not (run / 'responses' / (r['request_key'] + '.json')).exists()]
    # The first actual test response is retained, not repeated after a warmup.
    if pending:
        record = produce(pending.pop(0)); publish('smoke_complete')
        if record['status'] == 'generation_error': raise RuntimeError(record['error'])
        if not record.get('response', {}).get('content') or record.get('response', {}).get('stream_error'):
            raise RuntimeError('Smoke response was empty or stream failed; inspect the retained raw output before scaling')
    sm = session.client('sagemaker')
    if pending and receipt['target_replicas'] > 1:
        sm.update_endpoint_weights_and_capacities(EndpointName=receipt['endpoint'],
            DesiredWeightsAndCapacities=[{'VariantName': 'AllTraffic', 'DesiredInstanceCount': receipt['target_replicas']}])
        wait_ready(sm, receipt, receipt['target_replicas'], stopped)
    deadline = datetime.fromisoformat(receipt['deadline_utc']) - timedelta(minutes=10)
    errors = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for offset in range(0, len(pending), 8):
            if stopped.is_set() or datetime.now(timezone.utc) >= deadline:
                raise TimeoutError('Generation interrupted or cloud deadline reached; completed outputs preserved')
            for future in as_completed([pool.submit(produce, row) for row in pending[offset:offset + 8]]):
                result = future.result(); errors += result['status'] == 'generation_error'
            publish('generating')
            if errors >= 3: raise RuntimeError('Stopped after three infrastructure errors; no automatic candidate regeneration')
    export_candidates(run)
    upload(run / 'rewrites.jsonl', 'rewrites.jsonl')
    fields = ['query_index', 'dataset', 'query_id', 'split', 'model_id', 'status', 'generation_ms',
              'input_sql', 'rewritten_sql', 'error', 'prompt_tokens', 'completion_tokens', 'equivalence_status']
    output = BASE / 'qwen35_9b_zero_shot_rewrites.csv'
    with output.open('w', newline='') as target:
        writer = csv.DictWriter(target, fieldnames=fields); writer.writeheader()
        for row in inputs:
            r = json.loads((run / 'responses' / (row['request_key'] + '.json')).read_text())
            usage = r.get('response', {}).get('usage', {})
            writer.writerow({**{k: row[k] for k in ['query_index', 'dataset', 'query_id', 'split', 'input_sql']},
                'model_id': MODEL, 'status': r['status'], 'generation_ms': r['generation_ms'],
                'rewritten_sql': r.get('candidate_sql', ''), 'error': r.get('error', ''),
                'prompt_tokens': usage.get('prompt_tokens', ''), 'completion_tokens': usage.get('completion_tokens', ''),
                'equivalence_status': 'not_checked'})
    upload(output, output.name); publish('generation_complete')
    save(run / 'generation_complete.json', {'phase': 'complete'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'run', 'resume', 'cleanup'])
    parser.add_argument('--work-dir', type=Path, default=BASE / 'results/qwen35-9b-zero-shot-test-v1')
    parser.add_argument('--profile', default='default')
    parser.add_argument('--instance', default='ml.g6.xlarge')
    parser.add_argument('--replicas', type=int, default=4)
    parser.add_argument('--max-cloud-hours', type=float, default=4)
    args = parser.parse_args(); run = args.work_dir.resolve()
    os.environ.setdefault('AWS_SDK_UA_APP_ID', 'AWSSkill-SageMaker')
    if args.replicas != 4: parser.error('This authorized run uses four GPU replicas')
    if not 0 < args.max_cloud_hours <= 4: parser.error('Maximum cloud runtime is four hours')
    session = boto3.Session(profile_name=args.profile, region_name='us-east-2')
    if args.action == 'cleanup': cleanup(session, run); return 0
    inputs, requests, prepared = prepare(run)
    context = validate_context(run, requests)
    if args.action == 'prepare': print(json.dumps(prepared, indent=2)); return 0
    lock = (run / 'run.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if args.action == 'run' and (run / 'deployment.json').exists() and not (run / 'cleanup.json').exists():
        raise RuntimeError('An existing deployment requires explicit cleanup before a new launch')
    if args.action == 'run' and (run / 'deployment.json').exists():
        history = run / 'history' / datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')
        history.mkdir(parents=True, exist_ok=True)
        for name in ('deployment.json', 'cleanup.json', 'cleanup-endpoint-state.json'):
            if (run / name).exists(): (run / name).replace(history / name)
    stopped = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stopped.set()); signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    try:
        if args.action == 'resume':
            if (run / 'cleanup.json').exists(): raise ValueError('The saved endpoint was already cleaned up')
            receipt = json.loads((run / 'deployment.json').read_text())
            if receipt['model_id'] != MODEL or receipt['model_revision'] != REVISION or receipt['image'] != IMAGE:
                raise ValueError('Saved deployment does not match this experiment')
            if receipt['environment']['SM_VLLM_MAX_MODEL_LEN'] != '32768':
                raise ValueError('Saved deployment has an incompatible context size')
            if receipt.get('target_gpu_count') != 4: raise ValueError('Saved deployment GPU count differs')
        else:
            quota_codes = {'ml.g6.xlarge': 'L-D470D954', 'ml.g6.2xlarge': 'L-98BDE811',
                           'ml.g6.12xlarge': 'L-0A29AACF'}
            if args.instance not in quota_codes: raise ValueError('Only the verified low-cost L4 instance types are permitted')
            quota = session.client('service-quotas').get_service_quota(
                ServiceCode='sagemaker', QuotaCode=quota_codes[args.instance])['Quota']['Value']
            required_instances = 1 if args.instance == 'ml.g6.12xlarge' else args.replicas
            if quota < required_instances: raise ValueError('Four-GPU quota is not yet available for ' + args.instance)
            receipt = deploy(session, run, args.instance, args.replicas, args.max_cloud_hours)
        save(PUBLIC, {'status': 'creating_endpoint', 'model_id': MODEL, 'queries': len(inputs),
                      'requested_gpus': args.replicas, 'endpoint': receipt['endpoint'],
                      'updated_utc': datetime.now(timezone.utc).isoformat()})
        wait_ready(session.client('sagemaker'), receipt, stopped=stopped)
        generate(session, run, inputs, requests, receipt, stopped)
        return 0
    except Exception as error:
        save(PUBLIC, {'status': 'needs_attention', 'error': str(error), 'model_id': MODEL,
                      'updated_utc': datetime.now(timezone.utc).isoformat()})
        raise
    finally:
        cleanup(session, run)


if __name__ == '__main__':
    raise SystemExit(main())
