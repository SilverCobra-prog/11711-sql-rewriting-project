"""Package and submit the approved three-arm AWS GRPO pilot; no Modal GPUs.

Uses AWS CLI with ambient credentials. Source and inputs are restricted to this
experiment; the execution role cannot write to existing datasets or RL archives.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from datetime import datetime, timezone

from prepare_reward_penalty_pilot import ROOT, WORK, EXPERIMENT, SPLIT, CHANNELS
from grpo_common import checksum

ACCOUNT = '617847241307'
REGION = 'us-east-2'
BUCKET = 'sql-rewriting-data-617847241307-use2-20261122'
PREFIX = 'experiments/reward-penalty-pilot-20261208'
JOB = 'sql-reward-penalty-pilot-20261208-v1'
ROLE = 'SqlRewriteRewardPenaltyPilot20261208'
IMAGE = '763104351884.dkr.ecr.us-east-2.amazonaws.com/pytorch-training@sha256:504cf0a366ca08e48397300d310c8e2b36ab8d9b77008cd9adbd5cc96a032d1f'
SCRIPTS = ['aws_reward_penalty_job.py', 'train_iterative_grpo.py', 'grpo_common.py',
           'ministral_sft_common.py', 'grpo_timeout_termination.py', 'colab_grpo.py',
           'grpo_explain.py', 'grpo_golden.py', 'create_dataset_splits.py',
           'query_diagnostics.py', 'result_equivalence.py', 'report_reward_penalty_pilot.py',
           'reward_pilot_resume.py', 'grpo_generation_memory.py']


def aws(*arguments, parse=True, region=REGION):
    environment = {**os.environ, 'AWS_SDK_UA_APP_ID': 'AWSSkill-SageMaker'}
    result = subprocess.run(['aws', *arguments, '--region', region, '--output', 'json'],
                            check=False, capture_output=True, text=True, env=environment)
    if result.returncode:
        print(result.stderr.strip(), file=sys.stderr, flush=True)
        result.check_returncode()
    return json.loads(result.stdout) if parse and result.stdout.strip() else result.stdout


def payload_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()


def package():
    config = json.loads((EXPERIMENT / 'config.json').read_text())
    if config['training_queries'] != 100 or config['optimizer_steps_per_arm'] != 25:
        raise ValueError('Not the approved pilot configuration')
    golden = WORK / 'input/golden'
    if checksum(golden / 'golden_tasks.jsonl') != config['prepared_tasks_sha256']:
        raise ValueError('Prepared input checksum mismatch')
    source = WORK / 'input/source'
    source.mkdir(parents=True, exist_ok=True)
    # Export original SQL only. Never upload rewrite targets/review reasoning.
    export = {}
    fields = ('query_index', 'dataset', 'schema', 'query_id', 'sql', 'input_sha256')
    for name in ('golden', 'train', 'test', 'validation', 'id_test'):
        rows = [json.loads(line) for line in (SPLIT / (name + '.jsonl')).read_text().splitlines()]
        export[name + '.jsonl'] = ''.join(json.dumps({k: r[k] for k in fields}) + '\n' for r in rows).encode()
    export['execution_tasks.jsonl'] = (SPLIT / 'execution_tasks.jsonl').read_bytes()
    summary = json.loads((SPLIT / 'summary.json').read_text())
    summary['source_manifest_sha256'] = summary['manifest_sha256']
    summary['manifest_sha256'] = {name: hashlib.sha256(data).hexdigest() for name, data in export.items()}
    summary['export_policy'] = 'original SQL and execution metadata only; no optimized references or review reasoning'
    export['summary.json'] = payload_bytes(summary)
    prepared_manifest = json.loads((golden / 'preparation.json').read_text())
    prepared_manifest['source_golden_sha256'] = checksum(SPLIT / 'golden.jsonl')
    prepared_manifest['golden_sha256'] = hashlib.sha256(export['golden.jsonl']).hexdigest()
    (golden / 'preparation.json').write_bytes(payload_bytes(prepared_manifest))
    entries = {}
    for name in SCRIPTS:
        entries['scripts/' + name] = (ROOT / 'scripts' / name).read_bytes()
    for path in (ROOT / 'duckrl/duckrl').glob('*.py'):
        entries[str(path.relative_to(ROOT))] = path.read_bytes()
    for name, data in export.items():
        entries['benchmarks/splits/v8/' + name] = data
    for filename in ('config.json', 'train.indices.json', 'train.jsonl'):
        path = EXPERIMENT / filename
        entries[str(path.relative_to(ROOT))] = path.read_bytes()
    archive = source / 'project.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        for relative, data in sorted(entries.items()):
            info = tarfile.TarInfo('project/' + relative)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    (source / 'bootstrap.py').write_text(
        "import os,tarfile,runpy\n"
        "os.makedirs('/opt/ml/code',exist_ok=True)\n"
        "with tarfile.open('/opt/ml/input/data/source/project.tar.gz') as source:\n"
        "    source.extractall('/opt/ml/code',filter='data')\n"
        "runpy.run_path('/opt/ml/code/project/scripts/aws_reward_penalty_job.py',run_name='__main__')\n")
    manifest = dict(source_sha256=checksum(archive), source_files={name: hashlib.sha256(data).hexdigest() for name, data in entries.items()},
                    exported_split_manifest=summary['manifest_sha256'])
    (EXPERIMENT / 'source_receipt.json').write_bytes(payload_bytes(manifest))
    return source, golden


def permissions():
    keys = ['datasets/v1/benchmarks/' + relative for _, relative in CHANNELS.values()]
    object_arns = [f'arn:aws:s3:::{BUCKET}/{key}' for key in keys]
    statements = [
        dict(Effect='Allow', Action=['s3:GetBucketLocation'], Resource=f'arn:aws:s3:::{BUCKET}'),
        dict(Effect='Allow', Action=['s3:ListBucket'], Resource=f'arn:aws:s3:::{BUCKET}',
             Condition={'StringLike': {'s3:prefix': [PREFIX + '*', *[key + '*' for key in keys]]}}),
        dict(Effect='Allow', Action=['s3:GetObject'], Resource=[*object_arns, f'arn:aws:s3:::{BUCKET}/{PREFIX}/*']),
        dict(Effect='Allow', Action=['s3:PutObject', 's3:AbortMultipartUpload'], Resource=f'arn:aws:s3:::{BUCKET}/{PREFIX}/*'),
        dict(Effect='Allow', Action=['ecr:GetAuthorizationToken'], Resource='*'),
        dict(Effect='Allow', Action=['ecr:BatchGetImage', 'ecr:GetDownloadUrlForLayer', 'ecr:BatchCheckLayerAvailability'],
             Resource='arn:aws:ecr:us-east-2:763104351884:repository/pytorch-training'),
        dict(Effect='Allow', Action=['logs:CreateLogGroup'],
             Resource=f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs'),
        dict(Effect='Allow', Action=['logs:DescribeLogStreams'],
             Resource=f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs:*'),
        dict(Effect='Allow', Action=['logs:CreateLogStream', 'logs:PutLogEvents'],
             Resource=f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/TrainingJobs:log-stream:{JOB}/*'),
    ]
    # Check action names against the official downloaded authorization reference.
    for statement in statements:
        for action in statement['Action']:
            service, name = action.split(':')
            reference = json.loads(Path(f'/private/tmp/grpo-iam-{service}.json').read_text())
            if name not in {r['Name'] for r in reference['Actions']}:
                raise ValueError('Unverified IAM action ' + action)
    policy = dict(Version='2012-10-17', Statement=statements)
    trust = dict(Version='2012-10-17', Statement=[dict(Effect='Allow', Principal={'Service': 'sagemaker.amazonaws.com'},
        Action='sts:AssumeRole', Condition={'StringEquals': {'aws:SourceAccount': ACCOUNT},
        'ArnLike': {'aws:SourceArn': f'arn:aws:sagemaker:{REGION}:{ACCOUNT}:training-job/{JOB}'}})])
    (EXPERIMENT / 'execution_policy.json').write_bytes(payload_bytes(policy))
    (EXPERIMENT / 'execution_trust.json').write_bytes(payload_bytes(trust))
    return policy, trust


def request():
    def channel(name, uri):
        return dict(ChannelName=name, DataSource={'S3DataSource': dict(S3DataType='S3Prefix', S3Uri=uri,
            S3DataDistributionType='FullyReplicated')}, InputMode='File')
    inputs = [channel('source', f's3://{BUCKET}/{PREFIX}/input/source/'),
              channel('golden', f's3://{BUCKET}/{PREFIX}/input/golden/')]
    inputs += [channel(name, f's3://{BUCKET}/datasets/v1/benchmarks/{relative}') for name, relative in CHANNELS.values()]
    return dict(TrainingJobName=JOB, RoleArn=f'arn:aws:iam::{ACCOUNT}:role/{ROLE}',
        AlgorithmSpecification=dict(TrainingImage=IMAGE, TrainingInputMode='File',
            ContainerEntrypoint=['python', '-u', '/opt/ml/input/data/source/bootstrap.py']),
        InputDataConfig=inputs, ResourceConfig=dict(InstanceType='ml.g7e.12xlarge', InstanceCount=1, VolumeSizeInGB=200),
        OutputDataConfig=dict(S3OutputPath=f's3://{BUCKET}/{PREFIX}/output/'),
        CheckpointConfig=dict(S3Uri=f's3://{BUCKET}/{PREFIX}/checkpoints/', LocalPath='/opt/ml/checkpoints'),
        StoppingCondition=dict(MaxRuntimeInSeconds=43200), EnableManagedSpotTraining=False,
        EnableNetworkIsolation=False, EnableInterContainerTrafficEncryption=True,
        Environment=dict(AWS_DEFAULT_REGION=REGION, AWS_SDK_UA_APP_ID='AWSSkill-SageMaker'),
        Tags=[dict(Key='Project', Value='sql-rewriting'), dict(Key='Experiment', Value='reward-penalty-pilot'),
              dict(Key='MaxOptimizerStepsPerArm', Value='25')])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--submit', action='store_true')
    args = p.parse_args()
    if aws('sts', 'get-caller-identity')['Account'] != ACCOUNT:
        raise ValueError('Wrong AWS account')
    location = aws('s3api', 'get-bucket-location', '--bucket', BUCKET)['LocationConstraint']
    if location != REGION:
        raise ValueError('Wrong S3 region')
    quota = aws('service-quotas', 'get-service-quota', '--service-code', 'sagemaker', '--quota-code', 'L-99850E94')['Quota']
    if quota['Value'] < 1:
        raise ValueError('No quota for ml.g7e.12xlarge training; no quota increase requested')
    source, golden = package()
    policy, trust = permissions()
    validation = aws('accessanalyzer', 'validate-policy', '--policy-type', 'IDENTITY_POLICY', '--policy-document', json.dumps(policy))
    (EXPERIMENT / 'policy_validation.json').write_bytes(payload_bytes(validation))
    if any(r['findingType'] in ('ERROR', 'SECURITY_WARNING') for r in validation['findings']):
        raise ValueError('Execution policy validation failed')
    job = request()
    (EXPERIMENT / 'training_job.json').write_bytes(payload_bytes(job))
    print(json.dumps(dict(job=JOB, account=ACCOUNT, instance='ml.g7e.12xlarge', gpus=2,
                          arms=3, optimizer_steps_per_arm=25, training_queries_per_arm=100,
                          max_job_hours=12, submitted=False), indent=2), flush=True)
    if not args.submit:
        return
    existing = aws('sagemaker', 'list-training-jobs', '--name-contains', JOB)['TrainingJobSummaries']
    if any(r['TrainingJobName'] == JOB for r in existing):
        raise ValueError('This experiment job already exists; inspect it instead of launching a duplicate')
    roles = aws('iam', 'list-roles')['Roles']
    if not any(r['RoleName'] == ROLE for r in roles):
        aws('iam', 'create-role', '--role-name', ROLE, '--assume-role-policy-document', json.dumps(trust))
    aws('iam', 'put-role-policy', '--role-name', ROLE, '--policy-name', 'RewardPilotScopedAccess', '--policy-document', json.dumps(policy))
    aws('iam', 'wait', 'role-exists', '--role-name', ROLE, parse=False)
    for name, directory in [('source', source), ('golden', golden)]:
        aws('s3', 'sync', str(directory), f's3://{BUCKET}/{PREFIX}/input/{name}/', '--only-show-errors', parse=False)
    # Require every selected fixture and both frozen manifests in S3 before allocation.
    config = json.loads((EXPERIMENT / 'config.json').read_text())
    for item in config['fixtures']:
        remote = aws('s3api', 'head-object', '--bucket', BUCKET, '--key', f'{PREFIX}/input/golden/{item["path"]}')
        if remote['ContentLength'] != item['bytes']:
            raise ValueError('Incomplete uploaded fixture ' + item['path'])
    result = aws('sagemaker', 'create-training-job', '--cli-input-json', json.dumps(job))
    receipt = dict(**result, job_name=JOB, account=ACCOUNT, region=REGION,
                   submitted_utc=datetime.now(timezone.utc).isoformat(), s3_prefix=f's3://{BUCKET}/{PREFIX}/')
    (WORK / 'launch_receipt.json').write_bytes(payload_bytes(receipt))
    (EXPERIMENT / 'launch_receipt.json').write_bytes(payload_bytes(receipt))
    print(json.dumps(receipt, indent=2), flush=True)


if __name__ == '__main__':
    main()
