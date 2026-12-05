"""Sample golden rows as SFT examples: zero-shot prompt -> verified faster rewrite.

Every v5 golden row carries a rewrite that returned exactly the original's results on
the benchmark fixture and ran >1.1x faster in two independent paired timing rounds.
The user turn is the exact zero-shot test prompt (blind_rewrite_pass.INSTRUCTION +
<sql> block), so SFT trains on the same format the evaluation uses.

    python scripts/sample_sft_golden.py --n 50 --seed 11711
"""
import argparse
import ast
import hashlib
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def instruction():
    """INSTRUCTION read from blind_rewrite_pass.py without importing it (Unix-only deps)."""
    tree = ast.parse((ROOT / 'scripts/blind_rewrite_pass.py').read_text(encoding='utf-8'))
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'INSTRUCTION' for t in n.targets))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--split', default='v6')
    parser.add_argument('--n', type=int, default=50)
    parser.add_argument('--seed', type=int, default=11711)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()

    split = ROOT / 'benchmarks/splits' / args.split
    golden = split / 'golden.jsonl'
    rows = [json.loads(line) for line in golden.read_text(encoding='utf-8').splitlines() if line.strip()]
    rows.sort(key=lambda r: r['query_index'])
    tokens = {json.loads(line)['query_index']: json.loads(line)['prompt_tokens']
              for line in (split / 'prompt_token_counts.jsonl').read_text(encoding='utf-8').splitlines()
              if line.strip()}
    sample = sorted(random.Random(args.seed).sample(rows, args.n), key=lambda r: r['query_index'])

    prefix = instruction()
    output = args.output or ROOT / f'benchmarks/sft/{args.split}_golden_random{args.n}_seed{args.seed}.jsonl'
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('w', encoding='utf-8', newline='\n') as stream:
        for r in sample:
            assert r['qualification'].startswith('equivalent on benchmark fixture and >1.1x')
            assert min(r['confirmed_speedup'], r['confirmation_speedup']) > 1.1
            stream.write(json.dumps({
                'messages': [
                    {'role': 'user', 'content': prefix + '\n<sql>\n' + r['original_sql'] + '\n</sql>'},
                    {'role': 'assistant', 'content': r['rewrite_sql']},
                ],
                'query_index': r['query_index'], 'dataset': r['dataset'], 'schema': r['schema'],
                'query_id': r['query_id'], 'leakage_group': r['leakage_group'],
                'original_sql': r['original_sql'], 'rewrite_sql': r['rewrite_sql'],
                'confirmed_speedup': r['confirmed_speedup'],
                'confirmation_speedup': r['confirmation_speedup'],
                'manual_pass': r['manual_pass'], 'review_reasoning': r.get('review_reasoning'),
                'prompt_tokens': tokens.get(r['query_index']),
            }, ensure_ascii=False) + '\n')
    digest = hashlib.sha256(golden.read_bytes()).hexdigest()
    print(f'{len(sample)} of {len(rows)} golden rows (seed {args.seed}, golden sha256 {digest[:12]}) -> {output}')


if __name__ == '__main__':
    main()
