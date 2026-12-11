# /// script
# requires-python = ">=3.10"
# dependencies = ["tokenizers==0.22.2", "jinja2==3.1.6"]
# ///
"""Filter v2 training/validation by the configured SQL-only GRPO prompt budget."""
import argparse
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path

from deduplicate_dataset_splits import BASE, SPLITS, checksum, read_rows

MODEL = 'Qwen/Qwen3.5-9B'
REVISION = 'c202236235762e1c871ad0ccb60c8ee5ba337b9a'
TOKENIZER_SHA256 = '5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42'
TEMPLATE_SHA256 = 'a4aee8afcf2e0711942cf848899be66016f8d14a889ff9ede07bca099c28f715'
CONTEXT_LIMIT = 5120
OUTPUT_TOKENS = 2048
PROMPT_LIMIT = CONTEXT_LIMIT - OUTPUT_TOKENS


def instruction():
    tree = ast.parse((BASE.parent / 'scripts/blind_rewrite_pass.py').read_text())
    return next(ast.literal_eval(node.value) for node in tree.body
                if isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'INSTRUCTION' for t in node.targets))


class PromptCounter:
    def __init__(self, tokenizer_path, template_path):
        from jinja2.sandbox import ImmutableSandboxedEnvironment
        from tokenizers import Tokenizer

        if checksum(tokenizer_path) != TOKENIZER_SHA256:
            raise ValueError('Tokenizer differs from the pinned model tokenizer')
        if checksum(template_path) != TEMPLATE_SHA256:
            raise ValueError('Chat template differs from the pinned model template')
        self.tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.template = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True).from_string(
            template_path.read_text())
        self.instruction = instruction()

    def render(self, sql):
        content = self.instruction + '\n<sql>\n' + sql + '\n</sql>'
        return self.template.render(messages=[{'role': 'user', 'content': content}],
                                    add_generation_prompt=True, enable_thinking=False)

    def __call__(self, sql):
        return len(self.tokenizer.encode(self.render(sql), add_special_tokens=False).ids)


def filter_rows(partitions, count_prompt):
    kept, removed, audit = {}, [], []
    for split in SPLITS:
        kept[split] = []
        for row in partitions[split]:
            if split in ('train', 'validation'):
                tokens = count_prompt(row['sql'])
                entry = {k: row[k] for k in ('query_index', 'query_id', 'dataset', 'split', 'input_sha256')}
                entry.update(prompt_tokens=tokens, prompt_limit=PROMPT_LIMIT,
                             retained=tokens <= PROMPT_LIMIT)
                audit.append(entry)
                if tokens > PROMPT_LIMIT:
                    removed.append({**entry, 'reason': 'full_prompt_exceeds_training_context_budget'})
                    continue
            kept[split].append(row)
    return kept, removed, audit


def build(source, output, tokenizer_path, template_path):
    source, output = source.resolve(), output.resolve()
    if source == output:
        raise ValueError('Use a new version directory')
    parent = json.loads((source / 'summary.json').read_text())
    for name, expected in parent['manifest_sha256'].items():
        if checksum(source / name) != expected:
            raise ValueError('Frozen source changed: ' + name)
    counter = PromptCounter(tokenizer_path, template_path)
    original = {s: read_rows(source / (s + '.jsonl')) for s in SPLITS}
    partitions, removed, audit = filter_rows(original, counter)
    selected = {r['query_index'] for rows in partitions.values() for r in rows}
    tasks = [r for r in read_rows(source / 'execution_tasks.jsonl') if r['query_index'] in selected]
    if len(tasks) != len(selected) or {r['query_index'] for r in tasks} != selected:
        raise ValueError('Execution tasks do not cover retained queries')
    contents = {}
    for split, rows in partitions.items():
        # Preserve exact bytes for test manifests and their indices.
        if split in ('id_test', 'ood_test'):
            contents[split + '.jsonl'] = (source / (split + '.jsonl')).read_text()
            contents[split + '.indices.json'] = (source / (split + '.indices.json')).read_text()
        else:
            contents[split + '.jsonl'] = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
            contents[split + '.indices.json'] = json.dumps([r['query_index'] for r in rows], indent=2) + '\n'
    for name in ('test.jsonl', 'test.indices.json', 'removed_duplicates.jsonl', 'other_dataset_families.jsonl'):
        contents[name] = (source / name).read_text()
    for name, rows in [('execution_tasks.jsonl', tasks), ('removed_for_context.jsonl', removed),
                       ('prompt_token_counts.jsonl', audit)]:
        contents[name] = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
    contents['chat_template.jinja'] = template_path.read_text()
    summary = {
        **{k: parent[k] for k in ('seed', 'source_catalog_sha256', 'source_lock_sha256', 'grouping',
                                  'deduplication', 'group_leakage_count', 'other_dataset_overlap_count',
                                  'other_datasets_checked', 'excluded_indices', 'musicbrainz_included',
                                  'effi_sql_reference_examples_in_prompt', 'ood_scope')},
        'version': 'v3', 'parent_version': parent['version'],
        'parent_summary_sha256': checksum(source / 'summary.json'),
        'total_queries': len(selected), 'test_queries': parent['test_queries'],
        'counts': {s: dict(Counter(r['dataset'] for r in rows)) for s, rows in partitions.items()},
        'totals': {s: len(rows) for s, rows in partitions.items()},
        'removed_for_context': {s: dict(Counter(r['dataset'] for r in removed if r['split'] == s)) for s in SPLITS},
        'removed_for_context_total': len(removed),
        'context_filter': {
            'model_id': MODEL, 'model_revision': REVISION, 'splits': ['train', 'validation'],
            'context_limit': CONTEXT_LIMIT, 'reserved_output_tokens': OUTPUT_TOKENS,
            'max_prompt_tokens': PROMPT_LIMIT, 'tokenizer_sha256': checksum(tokenizer_path),
            'chat_template_sha256': checksum(template_path),
            'instruction_sha256': hashlib.sha256(counter.instruction.encode()).hexdigest(),
            'input_mode': 'sql', 'enable_thinking': False, 'truncation': False,
            'scope': 'Exact single-user SQL prompt with instructions and generation prefix. Additional examples or EXPLAIN plans require separate runtime checks.',
        },
        'runner_sha256': checksum(Path(__file__)),
        'manifest_sha256': {name: hashlib.sha256(content.encode()).hexdigest()
                            for name, content in sorted(contents.items())},
    }
    contents['summary.json'] = json.dumps(summary, indent=2) + '\n'
    for name, content in contents.items():
        if (output / name).exists() and (output / name).read_text() != content:
            raise ValueError('Output already contains different data: ' + name)
    output.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        (output / name).write_text(content)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=BASE / 'splits/v2')
    parser.add_argument('--output', type=Path, default=BASE / 'splits/v3')
    parser.add_argument('--tokenizer', type=Path,
                        default=BASE / 'results/qwen35-9b-zero-shot-test-v1/tokenizer.json')
    parser.add_argument('--chat-template', type=Path, default=BASE / 'splits/v3/chat_template.jinja')
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output, args.tokenizer, args.chat_template), indent=2))


if __name__ == '__main__':
    main()
