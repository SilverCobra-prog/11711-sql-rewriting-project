import ast
import csv
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from colab_grpo import TRAINING_RECEIPT, load_tasks, make_reward, prepare, validate_record
from compare_colab_shots import comparison
from grpo_common import (EXPERIMENT, MAX_SQL_TOKENS, MODEL, NUM_GENERATIONS, REVISION, ROOT,
    assert_no_held_out_overlap, checkpoint_key_for, family_fingerprint, held_out_signatures,
    lora_targets, prompt_content, read_jsonl)
from sagemaker_zero_shot import prepare as zero_prepare, request_for as zero_request

sys.path.insert(0, str(ROOT / 'duckrl'))
from duckrl import db, env  # noqa: E402


def fake_receipt(run, adapter='a' * 64, steps=7):
    run.mkdir(parents=True, exist_ok=True)
    from grpo_explain import POLICY, sha
    tests = read_jsonl(ROOT / 'benchmarks/splits/v1/test.jsonl')
    (run / 'test_explain_analyze.jsonl').write_text(''.join(json.dumps({
        'query_index': t['query_index'], 'input_sha256': t['input_sha256'], 'policy': POLICY,
        'analysis': 'original test plan', 'analysis_sha256': sha('original test plan')}) + '\n' for t in tests))
    (run / TRAINING_RECEIPT).write_text(json.dumps({'experiment': EXPERIMENT, 'num_generations': NUM_GENERATIONS,
                                                    'adapter_sha256': adapter, 'optimizer_steps': steps}))


class GrpoProtocolTests(unittest.TestCase):
    def test_prompt_adds_only_original_explain_analyze(self):
        sql = 'SELECT 42 FROM t'
        prompt = prompt_content(sql, 'HASH_JOIN rows=42')
        self.assertIn('<sql>\n' + sql + '\n</sql>', prompt)
        self.assertIn('HASH_JOIN rows=42', prompt)
        self.assertNotIn('Schema:', prompt)

    def test_frozen_training_pool_is_training_only_and_fits_budget(self):
        tasks, manifest = load_tasks()
        self.assertEqual(len(tasks), manifest['tasks'])
        self.assertTrue(all(t['dataset'] == 'sqlstorm' and t['schema'] in ('tpch', 'tpcds') for t in tasks))
        self.assertTrue(all(t['sql_tokens'] <= MAX_SQL_TOKENS and t['dev_rows'] > 0 for t in tasks))
        self.assertEqual(len({t['leakage_group'] for t in tasks}), len(tasks))

    def test_test_pass_reuses_zero_shot_prompts_but_keys_by_adapter(self):
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary) / 'a'
            with self.assertRaisesRegex(ValueError, 'receipt missing'):
                prepare(run)
            fake_receipt(run)
            inputs, requests, receipt = prepare(run)
            self.assertEqual((len(inputs), len(requests)), (1121, 1114))
            self.assertEqual((receipt['shot_count'], receipt['grpo_num_generations']), (0, 3))
            self.assertEqual(prepare(run), (inputs, requests, receipt))
            _, zero_requests, _ = zero_prepare(Path(temporary) / 'zero')
            other = Path(temporary) / 'b'; fake_receipt(other, adapter='b' * 64)
            _, other_requests, _ = prepare(other)
            self.assertNotEqual([r['request'] for r in requests], [r['request'] for r in zero_requests])
            self.assertTrue(all('original_explain_analyze' in r['request']['messages'][0]['content'] for r in requests))
            self.assertEqual([r['request'] for r in requests], [r['request'] for r in other_requests])
            keys = {r['request_key'] for r in requests}
            self.assertFalse(keys & {r['request_key'] for r in other_requests})
            self.assertFalse(keys & {r['request_key'] for r in zero_requests})

    def test_reject_base_model_and_three_shot_provenance(self):
        row = {'request_key': 'k', 'input_sha256': 's'}
        record = {**row, 'model_id': MODEL, 'model_revision': REVISION, 'experiment': EXPERIMENT,
                  'shot_count': 0, 'grpo_num_generations': 3, 'adapter_sha256': 'a', 'status': 'invalid_generation'}
        validate_record(row, record)
        for field, value in [('experiment', 'qwen35-9b-colab-nf4-test-v1'), ('shot_count', 3),
                             ('grpo_num_generations', 8), ('adapter_sha256', '')]:
            with self.assertRaisesRegex(ValueError, 'provenance'):
                validate_record(row, {**record, field: value})

    def test_monitor_recognizes_grpo_test_pass_worker(self):
        tree = ast.parse((ROOT / 'scripts/monitor_colab_a100.py').read_text())
        source = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == 'SNAPSHOT' for t in n.targets))
        call = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute) and n.func.attr == 'run')
        pattern = ast.literal_eval(call.args[0])[2]
        prefix = '/content/qwen-vllm-env/bin/python -u /content/11711-sql-rewriting-project/scripts/'
        self.assertIsNotNone(re.search(pattern, prefix + 'colab_vllm_zero_shot.py --grpo --work-dir /content/r'))
        self.assertIsNone(re.search(pattern, prefix + 'colab_grpo.py train --work-dir /content/r'))

    def test_comparison_labels_grpo(self):
        base = {'input_sql': 'SELECT 1', 'dataset': 'd', 'query_id': 'q', 'split': 'id_test',
                'rewritten_status': 'ok', 'equivalence_status': 'equivalent', 'rewritten_execution_ms': '20'}
        rows, summary = comparison({1: base}, {1: {**base, 'rewritten_execution_ms': '10'}}, 'grpo3')
        self.assertEqual(rows[0]['speedup_grpo3_over_zero_shot'], 2)
        self.assertEqual(summary['geometric_mean_speedup_grpo3_over_zero_shot'], 2)


class TestSetExclusionTests(unittest.TestCase):
    def test_training_pool_disjoint_from_zero_shot_run_inputs(self):
        csv.field_size_limit(2**31 - 1)
        with (ROOT / 'benchmarks/qwen35_9b_colab_nf4_zero_shot.csv').open(newline='', encoding='utf-8') as source:
            zero = list(csv.DictReader(source))
        self.assertEqual(len(zero), 1121)
        tasks, _ = load_tasks()
        check = assert_no_held_out_overlap(tasks, held_out_signatures(zero), 'zero-shot run')
        self.assertEqual(check['overlap'], 0)

    def test_guard_rejects_same_index_same_sql_and_literal_variants(self):
        test = read_jsonl(ROOT / 'benchmarks/splits/v1/test.jsonl')
        # Quoted identifiers keep their case in the fingerprint, so pick a query without them.
        target = next(r for r in test if re.search(r'\b\d+\b', r['sql']) and '"' not in r['sql'])
        signatures = held_out_signatures(test)
        variant = re.sub(r'\b(\d+)\b', lambda m: str(int(m[1]) + 1), target['sql'], count=1)
        cases = {'index': {'query_index': target['query_index'], 'sql': 'SELECT 1'},
                 'exact SQL': {'query_index': -1, 'sql': target['sql']},
                 'literal-only variant': {'query_index': -1, 'sql': '  ' + variant.upper() + '\n-- comment'}}
        for name, task in cases.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, 'overlap'):
                assert_no_held_out_overlap([task], signatures, 'test')
        assert_no_held_out_overlap([{'query_index': -1, 'sql': 'SELECT 424242 AS unrelated_guard_probe'}],
                                   signatures, 'test')

    def test_recomputed_fingerprint_matches_split_labels(self):
        test = read_jsonl(ROOT / 'benchmarks/splits/v1/test.jsonl')
        self.assertTrue(all(family_fingerprint(r['sql']) == r['leakage_group'] for r in test))


class NotebookTests(unittest.TestCase):
    def test_bootstrap_defines_phases_without_running_them_in_notebook_mode(self):
        namespace = {'NOTEBOOK': True, 'RUN_DIR': '/tmp/r', 'TRAIN_DIR': '/tmp/t'}
        exec(compile((ROOT / 'scripts/colab_grpo_bootstrap.py').read_text(), 'bootstrap', 'exec'), namespace)
        for phase in ('extract', 'install', 'train', 'package_adapter', 'test_pass', 'restore', 'sync', 'autosync'):
            self.assertTrue(callable(namespace[phase]))
        self.assertEqual(str(namespace['TRAIN']), str(Path('/tmp/t')))

    def test_notebook_embeds_the_controller_bundle(self):
        import io, zipfile
        from run_colab_grpo import bundle
        raw, sha = bundle()
        names = zipfile.ZipFile(io.BytesIO(raw)).namelist()
        for needed in ('scripts/colab_grpo_bootstrap.py', 'scripts/create_dataset_splits.py',
                       'benchmarks/grpo/v1/train_tasks.jsonl', 'benchmarks/splits/v1/test.jsonl'):
            self.assertIn(needed, names)
        notebook = json.loads((ROOT / 'notebooks/qwen35_9b_grpo3_colab.ipynb').read_text())
        self.assertIn(repr(sha), ''.join(''.join(c['source']) for c in notebook['cells']),
                      'Notebook is stale: run python scripts/build_grpo_notebook.py')


class ControllerRecoveryTests(unittest.TestCase):
    def test_allocation_retries_reuse_validated_source(self):
        import io, zipfile
        import run_colab_grpo as controller
        def archive(code):
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, 'w') as output:
                output.writestr('scripts/colab_grpo_bootstrap.py', code)
            return stream.getvalue()
        raw = archive('VALUE = 1\n')
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(controller, 'WORK', Path(temporary)), \
                patch.object(controller, '_FROZEN_BUNDLE', None), \
                patch.object(controller, 'bundle', return_value=(raw, 'sha')) as create:
            first = controller.frozen_bundle()
            create.return_value = (archive('VALUE = 2\n'), 'other')
            self.assertEqual(controller.frozen_bundle(), first)
            create.assert_called_once()
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(controller, 'WORK', Path(temporary)), \
                patch.object(controller, '_FROZEN_BUNDLE', None), \
                patch.object(controller, 'bundle', return_value=(archive('def broken('), 'bad')):
            with self.assertRaises(SyntaxError):
                controller.frozen_bundle()

    def test_setup_polls_remote_progress_after_launcher_exits(self):
        import run_colab_grpo as controller
        self.assertIn('GRPO_TRAINING_STARTING', controller.REMOTE_EVIDENCE)
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / 'runtime.log'
            log.write_text('GRPO_DETACHED_BOOTSTRAP_STARTED 123\n')
            with patch.object(controller, 'reached_remotely', return_value=True) as reached:
                controller.wait_for('GRPO_TRAINING_STARTING', Mock(poll=lambda: 0), log, 30, 'setup')
                reached.assert_called_once_with('GRPO_TRAINING_STARTING')


class MergeMappingTests(unittest.TestCase):
    def test_adapter_modules_map_to_released_text_weights_only(self):
        adapter = ['base_model.model.model.layers.0.self_attn.q_proj.lora_A.weight',
                   'base_model.model.model.layers.0.self_attn.q_proj.lora_B.weight']
        modules = lora_targets(adapter)
        self.assertEqual(list(modules), ['layers.0.self_attn.q_proj'])
        keys = ['model.language_model.layers.0.self_attn.q_proj.weight',
                'model.visual.blocks.layers.0.self_attn.q_proj.weight',
                'mtp.layers.0.self_attn.q_proj.weight',
                'model.language_model.layers.10.self_attn.q_proj.weight']
        self.assertEqual(checkpoint_key_for('layers.0.self_attn.q_proj', keys),
                         'model.language_model.layers.0.self_attn.q_proj.weight')
        with self.assertRaisesRegex(ValueError, 'Expected one'):
            checkpoint_key_for('layers.0.self_attn.q_proj', keys + ['other.layers.0.self_attn.q_proj.weight'])
        with self.assertRaisesRegex(ValueError, 'both'):
            lora_targets(adapter[:1])


class MergeTests(unittest.TestCase):
    def test_merge_adds_scaled_deltas_in_released_layout(self):
        try:
            import torch
            from safetensors.torch import load_file, save_file
        except ImportError:
            self.skipTest('torch/safetensors not installed')
        from unittest import mock
        from colab_grpo import merge
        with tempfile.TemporaryDirectory() as temporary:
            t = Path(temporary); source = t / 'source'; source.mkdir()
            target, decoy = 'model.language_model.layers.0.mlp.up_proj.weight', 'mtp.layers.0.mlp.up_proj.weight'
            weight, other = torch.randn(4, 3, dtype=torch.bfloat16), torch.randn(4, 3, dtype=torch.bfloat16)
            save_file({target: weight, decoy: other}, str(source / 'model-00001-of-00001.safetensors'),
                      metadata={'format': 'pt'})
            (source / 'config.json').write_text('{"architectures": ["Released"]}')
            adapter = t / 'train/adapter'; adapter.mkdir(parents=True)
            a, b = torch.randn(2, 3), torch.randn(4, 2)
            prefix = 'base_model.model.model.layers.0.mlp.up_proj.'
            save_file({prefix + 'lora_A.weight': a, prefix + 'lora_B.weight': b}, str(adapter / 'adapter_model.safetensors'))
            (adapter / 'adapter_config.json').write_text(json.dumps({'r': 2, 'lora_alpha': 4}))
            with mock.patch('huggingface_hub.snapshot_download', return_value=str(source)):
                receipt = merge(t / 'train', t / 'merged')
            merged = load_file(str(t / 'merged/model-00001-of-00001.safetensors'))
            self.assertTrue(torch.equal(merged[target], (weight.float() + 2 * (b @ a)).to(torch.bfloat16)))
            self.assertTrue(torch.equal(merged[decoy], other))
            self.assertEqual((t / 'merged/config.json').read_text(), (source / 'config.json').read_text())
            self.assertEqual(receipt['merged_modules'], 1)


class RewardTests(unittest.TestCase):
    def test_training_keeps_verification_unlimited(self):
        tree = ast.parse(Path(__file__).with_name('colab_grpo.py').read_text())
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and n.func.attr == 'configure']
        configured = {k.arg: k.value for call in calls for k in call.keywords}
        self.assertIsNone(ast.literal_eval(configured['verify_timeout_s']))
        self.assertNotIn('max_completion_tokens', configured)

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        specs = {'dev': (0.01, None, None), 'timing': (0.02, None, None),
                 'verify_dups': (0.01, 13, 'dups'), 'verify_sparse': (0.01, 14, 'sparse')}
        s = db.build_tpc(cls.tmp.name, 'tpch', specs)
        env.register_task_dbs('t', s['dev'], s['timing'], s['verify'])
        cls.reward = staticmethod(make_reward(env, Path(cls.tmp.name) / 'reward.jsonl', 1024))

    def score(self, text, original, tokens=10):
        return self.reward([[{'role': 'assistant', 'content': text}]], ['t'], [original],
                           completion_ids=[[0] * tokens])[0]

    def test_rewards_follow_equivalence_and_completion(self):
        original = ('SELECT o_orderkey FROM orders WHERE (SELECT count(*) FROM lineitem '
                    'WHERE l_orderkey = o_orderkey) > 0 ORDER BY o_orderkey')
        rewrite = ('SELECT o_orderkey FROM orders WHERE EXISTS (SELECT 1 FROM lineitem '
                   'WHERE l_orderkey = o_orderkey) ORDER BY o_orderkey')
        self.assertEqual(self.score(original, original), 0.0)                       # unchanged
        self.assertEqual(self.score('SELECT o_orderkey FROM orders ORDER BY o_orderkey', original), -2.0)
        self.assertEqual(self.score(rewrite, original, tokens=1024), -2.0)           # cut off at the cap
        self.assertEqual(self.score('DELETE FROM orders', original), -2.0)
        self.assertGreaterEqual(self.score('```sql\n' + rewrite + '\n```', original), -0.85)
        self.assertGreater(Path(self.tmp.name, 'reward.jsonl').stat().st_size, 0)

    def test_optional_copy_penalties_remain_configurable(self):
        from unittest import mock
        REWARD_SETTINGS = dict(trivial_penalty=.2, same_plan_penalty=.05, bonus_requires_benefit=True, resource_benefit_min=.1)
        original = ('SELECT o_orderkey FROM orders WHERE (SELECT count(*) FROM lineitem '
                    'WHERE l_orderkey = o_orderkey) > 0 ORDER BY o_orderkey')
        rewrite = ('SELECT o_orderkey FROM orders WHERE EXISTS (SELECT 1 FROM lineitem '
                   'WHERE l_orderkey = o_orderkey) ORDER BY o_orderkey')
        defaults = {k: getattr(env.CFG, k) for k in REWARD_SETTINGS}
        def fresh(**settings):
            env.configure(**settings); env._SCORE_CACHE.clear(); env._ORIG_METRICS.clear()
        try:
            fresh(**REWARD_SETTINGS)
            self.assertAlmostEqual(self.score(original, original), -0.2)                 # verbatim copy
            self.assertAlmostEqual(self.score(original.replace(' ', '\n  '), original), -0.2)  # whitespace only
            self.assertEqual(self.score('SELECT o_orderkey FROM orders ORDER BY o_orderkey', original), -2.0)
            # A correct plan change with no measured benefit earns no correctness bonus in v2 ...
            flat = {'rows_scanned': 10.0, 'cpu_time': 1.0, 'peak_memory': 4096.0}
            with mock.patch.object(env, '_paired_times', return_value=(1.0, 1.0)), \
                 mock.patch.object(env, 'profile_json', return_value={}), \
                 mock.patch.object(env, 'resource_metrics', return_value=flat), \
                 mock.patch.object(env, 'plan_fingerprint', side_effect=lambda cur, sql: sql):
                self.assertAlmostEqual(self.score(rewrite, original), 0.0)
                fresh(**defaults)                                                         # ... v1 paid +0.10
                self.assertAlmostEqual(self.score(rewrite, original), 0.10)
                fresh(**REWARD_SETTINGS)
                with mock.patch.object(env, '_paired_times', return_value=(2.0, 1.0)):   # 2x faster
                    self.assertGreater(self.score(rewrite, original), 0.10)
            # Ordering: real change without benefit > same plan > copy > failure.
            self.assertLess(-REWARD_SETTINGS['trivial_penalty'], -REWARD_SETTINGS['same_plan_penalty'])
        finally:
            fresh(**defaults)

    def test_compare_handles_nested_result_values(self):
        # LIST/STRUCT/MAP columns come back as list/dict, which crashed Counter during GRPO.
        import duckdb
        cur = duckdb.connect().cursor()
        q = ("SELECT * FROM (VALUES (1, [1.0, 2.0], {'a': 1}, MAP {'k': [3]}), "
             "(2, [], {'a': NULL}, MAP {})) t(i, l, s, m)")
        self.assertEqual(env.compare(cur, q, q, False, 10)[0], 'match')
        self.assertEqual(env.compare(cur, q + ' ORDER BY i', q + ' ORDER BY i DESC', True, 10)[0], 'mismatch')
        other = q.replace('[1.0, 2.0]', '[2.0, 1.0]')                          # list order matters
        self.assertEqual(env.compare(cur, q, other, False, 10)[0], 'mismatch')
        self.assertEqual(env.compare(cur, 'SELECT [1.0000001::DOUBLE]', 'SELECT [1.0::DOUBLE]', False, 10)[0], 'match')


if __name__ == '__main__':
    unittest.main()
