"""LLM-R2 adaptation: released retrieval/rule prompt + Bedrock Ministral.

Runs on OOD v8 only. Released public demonstration originals and rule labels are
filtered against held-out SQL (including literal-normalized AST matches); their
rewritten SQL and test reference files are never loaded into the model prompt.
The released SentBERT variant runs on CPU. The optional contrastive path rejects
incompatible released weights rather than silently initializing missing layers.
All SQL requires independent exact DuckDB verification and paired timing.
"""
import argparse
import ast
from collections import Counter
import csv
import contextlib
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import types

import numpy as np
import torch
from sentence_transformers import SentenceTransformer
import sqlglot
from sqlglot import exp

import manual_pass_harness as harness
from run_rule_baselines import ROOT, OUT, Worker, append


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fingerprint(sql):
    """Conservative decontamination: normalize literals, quoting and case.

    Not a claim of full semantic/family disjointness. Reject pool parse failures.
    """
    try:
        tree = sqlglot.parse_one(sql, read='duckdb')
        if tree is None:
            return None
        for literal in list(tree.find_all(exp.Literal)):
            literal.replace(exp.Literal.string('?') if literal.is_string else exp.Literal.number('0'))
        for identifier in tree.find_all(exp.Identifier):
            identifier.set('this', identifier.this.lower().removeprefix('calcite_'))
            identifier.set('quoted', False)
        return tree.sql(dialect='duckdb', pretty=False).lower().rstrip(';')
    except Exception:
        return None


def load_definitions(path, names=None, namespace=None, module_name=None):
    """Load explicit definitions from pinned source, omitting entry points/imports.

    This avoids upstream network downloads/global model construction and hardcoded
    OpenAI/PostgreSQL execution. The actual encoder/model definitions are retained.
    """
    tree = ast.parse(path.read_text())
    nodes = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            if names is None or node.name in names:
                nodes.append(node)
        elif isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if names is not None and any(t in names for t in targets):
                nodes.append(node)
    module = types.ModuleType(module_name or path.stem)
    module.__dict__.update(namespace or {})
    if module_name:
        sys.modules[module_name] = module
    code = ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *nodes], type_ignores=[]))
    exec(compile(code, str(path), 'exec'), module.__dict__)
    return module


def plan_tree(text, metadata):
    lines = [line for line in text.splitlines() if ': rowcount' in line]
    if not lines:
        raise ValueError('No cost-annotated Calcite plan')
    heights = [(len(line) - len(line.lstrip())) // 2 for line in lines]
    nodes = [line.strip() for line in lines]
    return metadata.create_nested_tree(heights, nodes, False)


class CachedSentences:
    def __init__(self, model):
        self.model, self.values = model, {}

    def warm(self, texts):
        missing = sorted(set(texts) - self.values.keys())
        if missing:
            vectors = self.model.encode(missing, batch_size=64, show_progress_bar=False)
            self.values.update(zip(missing, vectors))

    def encode(self, texts):
        self.warm(texts)
        return np.stack([self.values[text] for text in texts])


class Selector:
    def __init__(self, source, minilm):
        import torch.nn as nn
        import torch.nn.functional as functional
        import transformers
        from transformers.activations import gelu
        from transformers.modeling_outputs import SequenceClassifierOutput
        from collections import deque
        torch.set_num_threads(2)
        torch.manual_seed(0)
        self.sentences = CachedSentences(SentenceTransformer(str(minilm), device='cpu', local_files_only=True))
        self.encoder = load_definitions(source / 'src/encoder.py', namespace=dict(
            os=os, math=math, np=np, torch=torch, nn=nn, F=functional, deque=deque), module_name='encoder')
        # The sole non-definition needed by the released encoder is its operator list.
        operator_module = load_definitions(source / 'src/encoder.py', names={'rel_list'})
        self.encoder.rel_list = operator_module.rel_list
        self.metadata = load_definitions(source / 'src/get_query_meta.py', names={'process_plan_node', 'create_nested_tree'})
        model_globals = dict(self.encoder.__dict__)
        model_globals.update(torch=torch, nn=nn, transformers=transformers, gelu=gelu,
                             SequenceClassifierOutput=SequenceClassifierOutput)
        definitions = load_definitions(source / 'src/models.py', namespace=model_globals)
        self.model = definitions.QueryformerForCL()
        checkpoint = source / 'src/simcse_models/tpch/pytorch_model.bin'
        state = torch.load(checkpoint, map_location='cpu', weights_only=True)
        incompatible = self.model.load_state_dict(state, strict=False)
        if any(k.startswith('enc_eval.') for k in incompatible.missing_keys) or incompatible.unexpected_keys:
            raise ValueError(f'Incomplete released selector weights: {incompatible}')
        self.model.eval()
        self.weight_sha256 = digest(checkpoint)

    def encode(self, texts):
        trees = [plan_tree(t, self.metadata) for t in texts]
        details = []
        def visit(node):
            if isinstance(node, dict):
                details.append(node['Node_Detail'])
            elif isinstance(node, list):
                for child in node:
                    visit(child)
        for tree in trees:
            visit(tree)
        self.sentences.warm(details)
        features = [[self.encoder.QueryFormerPreprocess(self.encoder.traversePlan(t), self.sentences).__getitem__()] for t in trees]
        batch = self.encoder.eval_collator(features)
        with torch.inference_mode():
            result = self.model(**batch, eval=True).cpu().numpy()
        if not np.isfinite(result).all():
            raise ValueError('Nonfinite selector embedding')
        return result


class SentenceSelector:
    """The released method='sentbert' option from LLM_R2.py."""
    def __init__(self, minilm):
        torch.set_num_threads(2)
        self.model = SentenceTransformer(str(minilm), device='cpu', local_files_only=True)
        self.weight_sha256 = None

    def encode(self, texts):
        result = self.model.encode(texts, batch_size=32, show_progress_bar=False)
        if not np.isfinite(result).all():
            raise ValueError('Nonfinite sentence embedding')
        return result


class Bedrock:
    def __init__(self, args, path):
        import boto3
        from botocore.config import Config
        self.model, self.path = args.model, path
        self.client = boto3.Session(region_name=args.region).client('bedrock-runtime', config=Config(
            retries={'mode': 'adaptive', 'max_attempts': 3}, connect_timeout=15, read_timeout=120))

    def call(self, messages, index):
        system = [{'text': m['content']} for m in messages if m['role'] == 'system']
        ordinary = [{'role': m['role'], 'content': [{'text': m['content']}]} for m in messages if m['role'] != 'system']
        start = time.monotonic()
        response = self.client.converse(modelId=self.model, system=system, messages=ordinary,
                                        inferenceConfig={'maxTokens': 1024, 'temperature': 0.0})
        text = ''.join(b.get('text', '') for b in response['output']['message']['content'])
        append(self.path, dict(query_index=index, messages=messages, response=text,
                               stop_reason=response['stopReason'], usage=response['usage'],
                               seconds=time.monotonic() - start, model=self.model))
        if response['stopReason'] != 'end_turn':
            raise ValueError('Incomplete Bedrock response: ' + response['stopReason'])
        return text


def parse_rules(text, allowed):
    if 'empty list' in text.lower():
        return []
    candidates = re.findall(r'\[[\s\S]*?\]', text)
    for candidate in candidates:
        try:
            rules = ast.literal_eval(candidate)
        except (ValueError, SyntaxError):
            continue
        if isinstance(rules, list) and all(isinstance(r, str) and r.upper() in allowed for r in rules):
            return [r.upper() for r in rules]
    raise ValueError('Response did not contain a valid rule sequence')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source-root', type=Path, default=Path('/private/tmp/sql-rule-baselines'))
    p.add_argument('--output-dir', type=Path, default=OUT / 'llmr2')
    p.add_argument('--model', default='mistral.ministral-3-14b-instruct')
    p.add_argument('--region', default='us-east-2')
    p.add_argument('--selector', choices=['sentbert', 'contrastive'], default='sentbert')
    p.add_argument('--pool-limit', type=int, help='Smoke tests only; recorded as an adaptation if set')
    p.add_argument('--limit', type=int)
    args = p.parse_args()
    directory = args.output_dir
    directory.mkdir(parents=True, exist_ok=True)
    def status(phase, **details):
        (directory / 'status.json').write_text(json.dumps(dict(
            phase=phase, pid=os.getpid(), updated_utc=harness.utc_now(), total_queries=271, **details), indent=2) + '\n')
    status('preparing_demonstrations')
    source = args.source_root / 'LLM-R2'
    if __import__('subprocess').check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip() != '91ba530b45b1353d6d2cc45d816dfefc34dbad92':
        raise ValueError('Unexpected LLM-R2 source revision')
    rows = harness.read_jsonl(ROOT / 'benchmarks/splits/v8/ood_test.jsonl')
    if len(rows) != 271 or any(harness.sha256(r['sql']) != r['input_sha256'] for r in rows):
        raise ValueError('Unexpected OOD set size or input checksum mismatch')
    heldout = {fingerprint(r['sql']) for r in rows} - {None}
    exact_heldout = {harness.normalized(r['sql']) for r in rows}
    # Reuse only input catalog descriptions, never another method's SQL or measurements.
    catalogs = {r['query_index']: {k: r[k] for k in ('ddl', 'schema', 'schema_notes', 'cardinality_source', 'schema_policy')}
                for r in harness.read_jsonl(OUT / 'calcite/generation.jsonl')}
    engine_args = types.SimpleNamespace(source_root=args.source_root, jar=args.source_root / 'llmr2-runtime.jar',
                                        baseline='llmr2', generation_timeout=60)
    worker = Worker(engine_args, directory)
    selector = (Selector(source, args.source_root / 'minilm') if args.selector == 'contrastive'
                else SentenceSelector(args.source_root / 'minilm'))
    cache = directory / 'preparation'
    cache.mkdir(exist_ok=True)
    plan_path = cache / 'demo_plans.jsonl'
    demo_plan_cache = {r['id']: r for r in harness.read_jsonl(plan_path)} if plan_path.exists() else {}
    pools, counts = [], Counter()
    allowed = set(re.findall(r'rulename2rule\.put\("([A-Z_0-9]+)"', (source / 'src/src/rule_rewriter.java').read_text()))
    try:
        paths = sorted((source / 'data/data_llmr2/pools').glob('*_updated.csv'),
                       key=lambda path: (path.name.startswith('neg_'), path.name))
        for path in paths:
            with path.open() as stream:
                for number, row in enumerate(csv.DictReader(stream)):
                    sql = row['original_sql']
                    identity = path.name + ':' + str(number)
                    fp = fingerprint(sql)
                    if fp is None or fp in heldout or harness.normalized(sql) in exact_heldout:
                        counts['excluded_heldout_or_unparseable'] += 1
                        continue
                    try:
                        rules = ast.literal_eval(row['activated_rules'])
                    except (ValueError, SyntaxError):
                        counts['invalid_rules'] += 1
                        continue
                    if not isinstance(rules, list) or not all(isinstance(r, str) and r.upper() in allowed for r in rules):
                        counts['invalid_rules'] += 1
                        continue
                    db_id = row['db_id']
                    schema_name = 'job' if db_id == 'imdb' else db_id
                    schema_path = source / f'data/data_llmr2/schemas/{schema_name}.json'
                    if not schema_path.exists():
                        counts['missing_demo_schema'] += 1
                        continue
                    if args.selector == 'contrastive' and identity not in demo_plan_cache:
                        result = worker.request(dict(sql=sql, schema=json.loads(schema_path.read_text()), operation='plan'))
                        demo_plan_cache[identity] = dict(id=identity, input_sha256=harness.sha256(sql), **result)
                        append(plan_path, demo_plan_cache[identity])
                    if args.selector == 'contrastive':
                        result = demo_plan_cache[identity]
                        if result['input_sha256'] != harness.sha256(sql):
                            raise ValueError('Stale demo plan cache')
                        if result['status'] != 'generated':
                            counts['demo_plan_error'] += 1
                            continue
                    pools.append(dict(id=identity, sql=sql, rules=[r.upper() for r in rules], domain=schema_name,
                                      plan_text=demo_plan_cache[identity]['plan_text'] if args.selector == 'contrastive' else None))
                    if len(pools) % 100 == 0:
                        print(f'Prepared {len(pools)} filtered public demonstrations', flush=True)
                        status('preparing_demonstrations', eligible_demonstrations=len(pools), filter_counts=dict(counts))
                    if args.pool_limit and len(pools) >= args.pool_limit:
                        break
            if args.pool_limit and len(pools) >= args.pool_limit:
                break
        if not pools:
            raise ValueError('No eligible demonstrations remain')
        embeddings, eligible = [], []
        # Encode small batches so one unsupported plan cannot discard the rest.
        if args.selector == 'sentbert':
            pool_key = hashlib.sha256(json.dumps([(d['id'], d['sql'], d['rules']) for d in pools]).encode()).hexdigest()
            vector_path = cache / ('sentbert-' + pool_key + '.npz')
            if vector_path.exists():
                with np.load(vector_path, allow_pickle=False) as saved:
                    embeddings = list(saved['vectors'])
                eligible = pools
            else:
                for start in range(0, len(pools), 32):
                    batch = pools[start:start + 32]
                    embeddings.extend(selector.encode([d['sql'] for d in batch]))
                    eligible.extend(batch)
                    if start % 320 == 0:
                        print(f'Encoded {len(eligible)}/{len(pools)} SentBERT demonstrations', flush=True)
                        status('encoding_demonstrations', encoded=len(eligible), eligible_demonstrations=len(pools))
                np.savez_compressed(vector_path, vectors=np.stack(embeddings))
        for i, demo in enumerate(pools if args.selector == 'contrastive' else []):
            try:
                embedding = selector.encode([demo['plan_text']])[0]
            except Exception as error:
                counts['demo_selector_error'] += 1
                continue
            embeddings.append(embedding)
            eligible.append(demo)
            if len(eligible) % 100 == 0:
                print(f'Encoded {len(eligible)} demonstrations [{i+1}/{len(pools)}]', flush=True)
        vectors = np.stack(embeddings)
        norms = np.linalg.norm(vectors, axis=1)
        if (norms == 0).any():
            raise ValueError('Zero selector embedding')
        vectors = vectors / norms[:, None]
        receipt = dict(model=args.model, region=args.region, method=f'LLM-R2 {args.selector} Bedrock/DuckDB adaptation',
                       source_commit='91ba530b45b1353d6d2cc45d816dfefc34dbad92',
                       selector_checkpoint_sha256=selector.weight_sha256,
                       test_sha256=digest(ROOT / 'benchmarks/splits/v8/ood_test.jsonl'),
                       queries=271, demonstrations=len(eligible), demonstration_filter_counts=dict(counts),
                       prompt_demonstrations=1, temperature=0, max_tokens=1024,
                       demonstration_domains='dataset-specific pools; TPC-DS uses DSB pool (shared schema)',
                       pool_limit=args.pool_limit, selector=args.selector,
                       embedding_model='sentence-transformers/all-MiniLM-L6-v2',
                       embedding_weights_sha256=digest(args.source_root / 'minilm/model.safetensors'),
                       ranking=('descending cosine similarity, released sentbert variant' if args.selector == 'sentbert'
                                else 'descending cosine similarity; corrects upstream descending cosine-distance ordering'),
                       contrastive_checkpoint_status='incompatible with released encoder: missing mlp_c/fc1/fc2, unexpected ffn; not used in sentbert variant',
                       adaptations=['Bedrock Ministral replaces GPT-3.5-Turbo', 'DuckDB execution and catalog schemas',
                                    'public demonstration originals filtered for literal-normalized heldout AST overlap',
                                    'native SQL retained without upstream reserved-word renaming',
                                    'released rule application via JPype; no PostgreSQL equivalence checker',
                                    'unknown types/decimal precision follow released Java schema handling; exact DuckDB check required'])
        (directory / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
        prompts = load_definitions(source / 'src/LLM_R2.py', names={
            'agge_rewrite_rules', 'filt_rewrite_rules', 'join_rewrite_rules', 'sort_rewrite_rules',
            'union_rewrite_rules', 'generate_turbo_prompt_light'})
        bedrock = Bedrock(args, directory / 'bedrock_calls.jsonl')
        output = directory / 'generation.jsonl'
        done = {r['query_index']: r for r in harness.read_jsonl(output)} if output.exists() else {}
        for number, row in enumerate(rows[:args.limit] if args.limit else rows, 1):
            index = row['query_index']
            if index in done:
                if done[index]['input_sha256'] != row['input_sha256']:
                    raise ValueError('Stale test generation')
                continue
            record = {k: row[k] for k in ('query_index', 'dataset', 'query_id', 'input_sha256')}
            record['eval_set'] = 'ood_test'
            try:
                request = dict(sql=row['sql'], **catalogs[index])
                plan = worker.request(dict(request, operation='plan'))
                if plan['status'] != 'generated':
                    record.update(plan)
                else:
                    vector = selector.encode([plan['plan_text'] if args.selector == 'contrastive' else row['sql']])[0]
                    domain = 'dsb' if row['dataset'] == 'tpcds' else row['dataset']
                    candidates = np.array([i for i, demo in enumerate(eligible) if demo['domain'] == domain])
                    if not len(candidates):
                        raise ValueError(f'No decontaminated demonstrations available for {domain}')
                    similarity = vectors[candidates] @ (vector / np.linalg.norm(vector))
                    selected = eligible[int(candidates[int(np.argmax(similarity))])]
                    promo = [('', selected['sql'], '', str(selected['rules']))]
                    with contextlib.redirect_stdout(io.StringIO()):
                        messages = prompts.generate_turbo_prompt_light('', row['sql'], '', promo)
                    response = bedrock.call(messages, index)
                    rules = parse_rules(response, allowed)
                    result = worker.request(dict(request, rules=rules))
                    record.update(result, selected_demo_id=selected['id'], selected_demo_sql=selected['sql'],
                                  selected_demo_rules=selected['rules'], proposed_rules=rules,
                                  selected_demo_domain=selected['domain'],
                                  demo_similarity=float(np.max(similarity)), response=response)
            except Exception as error:
                # AWS auth/permission problems are run-level blockers, not SQL failures.
                from botocore.exceptions import ClientError, NoCredentialsError, CredentialRetrievalError
                if isinstance(error, (ClientError, NoCredentialsError, CredentialRetrievalError)):
                    raise
                record.update(status='generation_error', error=str(error)[:4000])
            append(output, record)
            done[index] = record
            status('generating', completed_queries=len(done), last_query=index, last_status=record['status'])
            print(f'llmr2 generate [{number}/271] {index}: {record["status"]}', flush=True)
        status('generation_complete', completed_queries=len(done))
    finally:
        worker.close()


if __name__ == '__main__':
    main()
