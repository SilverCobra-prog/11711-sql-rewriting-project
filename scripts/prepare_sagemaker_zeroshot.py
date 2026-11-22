# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Freeze held-out zero-shot prompts; this does not deploy or invoke SageMaker."""
import argparse
from collections import Counter
import json
from pathlib import Path

from benchmark_duckdb import BASE, checksum
from blind_rewrite_pass import INSTRUCTION, digest, read_jsonl
from query_diagnostics import save


def prepare(split, output):
    summary = json.loads((split / 'summary.json').read_text())
    expected = summary['manifest_sha256']['test.jsonl']
    if checksum(split / 'test.jsonl') != expected:
        raise ValueError('Frozen test manifest changed')
    rows = read_jsonl(split / 'test.jsonl')
    if Counter(r['split'] for r in rows) != {'id_test': 550, 'ood_test': 571}:
        raise ValueError('Expected 550 ID and 571 OOD cases')
    if len({r['query_index'] for r in rows}) != 1121:
        raise ValueError('Duplicate test indices')
    requests = []
    for row in rows:
        if digest(row['sql']) != row['input_sha256']:
            raise ValueError('Input SQL checksum changed')
        # Only messages and generation settings go to a serving adapter.
        # IDs and split membership are local bookkeeping, never model context.
        request = {
            'messages': [{'role': 'user', 'content':
                         INSTRUCTION + '\n<sql>\n' + row['sql'] + '\n</sql>'}],
            'temperature': 0.0, 'max_tokens': 8192,
            'chat_template_kwargs': {'enable_thinking': False},
        }
        requests.append({
            'query_index': row['query_index'], 'split': row['split'],
            'input_sha256': row['input_sha256'],
            'prompt_sha256': digest(json.dumps(request, sort_keys=True)),
            'request': request,
        })
    output.mkdir(parents=True, exist_ok=True)
    target = output / 'prompts.jsonl'
    content = ''.join(json.dumps(r) + '\n' for r in requests)
    if target.exists() and target.read_text() != content:
        raise ValueError('Prepared prompts changed; use a new output directory')
    target.write_text(content)
    metadata = {
        'status': 'prepared_not_invoked', 'queries': len(requests),
        'model_id': 'Qwen/Qwen3.8-27B',
        'source_revision': '37561816e66b5b9153b1b64c10968c18c1e6f4a0',
        'shot_count': 0, 'candidates_per_query': 1,
        'test_manifest_sha256': expected, 'instruction_sha256': digest(INSTRUCTION),
        'prompts_sha256': checksum(target),
        'request_format': 'Logical chat contract; adapt to the verified serving container API before invocation.',
        'deployment_verified': False,
    }
    save(output / 'prepare.json', metadata)
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split-dir', type=Path, default=BASE / 'splits/v1')
    parser.add_argument('--output-dir', type=Path,
                        default=BASE / 'results/qwen-sagemaker-heldout-v1')
    args = parser.parse_args()
    print(json.dumps(prepare(args.split_dir, args.output_dir), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
