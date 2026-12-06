"""Local checks for the Ministral SFT pipeline (no GPU needed).

    uv run --with torch --with safetensors --with tokenizers python -m unittest scripts/test_ministral_sft.py
Set MINISTRAL_TOKENIZER to a downloaded tokenizer.json to also check tokenization.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import colab_ministral_sft as vm  # noqa: E402
import ministral_sft_common as common  # noqa: E402


class PromptTest(unittest.TestCase):
    def test_user_turn_is_the_zero_shot_prompt(self):
        sys.path.insert(0, str(common.ROOT / 'scripts'))
        from sample_sft_golden import instruction
        self.assertEqual(common.user_message('SELECT 1'), instruction() + '\n<sql>\nSELECT 1\n</sql>')
        self.assertEqual(common.prompt_text('SELECT 1'), '<s>[INST]' + common.user_message('SELECT 1') + '[/INST]')
        self.assertNotIn('SYSTEM_PROMPT', common.prompt_text('SELECT 1'))
        self.assertEqual(common.completion_text('SELECT 2'), 'SELECT 2</s>')

    @unittest.skipUnless(os.environ.get('MINISTRAL_TOKENIZER'), 'set MINISTRAL_TOKENIZER')
    def test_tokenization(self):
        folder = Path(tempfile.mkdtemp())
        (folder / 'tokenizer.json').write_bytes(Path(os.environ['MINISTRAL_TOKENIZER']).read_bytes())
        tok = vm.tokenizer(folder)
        ids = vm.prompt_ids(tok, 'SELECT 1')
        self.assertEqual((ids[0], ids[1], ids[-1]), (vm.BOS, vm.INST, vm.END_INST))
        completion = tok.encode(common.completion_text('SELECT 1'), add_special_tokens=False).ids
        self.assertEqual(completion[-1], vm.EOS)
        self.assertNotIn(vm.BOS, completion)


class MergeTest(unittest.TestCase):
    def check(self, prefix):
        import torch
        from safetensors.torch import load_file, save_file
        torch.manual_seed(0)
        with tempfile.TemporaryDirectory() as tmp:
            base, adapter, out = Path(tmp, 'base'), Path(tmp, 'adapter'), Path(tmp, 'out')
            base.mkdir(); adapter.mkdir()
            names = {f'{prefix}layers.{i}.self_attn.q_proj.weight': (6, 4) for i in (1, 11)}
            names['vision_tower.transformer.layers.1.attention.q_proj.weight'] = (6, 4)
            names['lm_head.weight'] = (8, 4)
            tensors = {n: torch.randn(*s).to(torch.bfloat16) for n, s in names.items()}
            save_file({n: tensors[n] for n in list(tensors)[:2]}, str(base / 'model-00001-of-00002.safetensors'))
            save_file({n: tensors[n] for n in list(tensors)[2:]}, str(base / 'model-00002-of-00002.safetensors'))
            index = {'weight_map': {n: f'model-0000{1 if k < 2 else 2}-of-00002.safetensors'
                                    for k, n in enumerate(tensors)}}
            (base / 'model.safetensors.index.json').write_text(json.dumps(index))
            (base / 'config.json').write_text('{}'); (base / 'tokenizer.json').write_text('{}')
            lora = {}
            for i in (1, 11):
                stem = f'base_model.model.model.language_model.layers.{i}.self_attn.q_proj'
                lora[stem + '.lora_A.weight'] = torch.randn(2, 4)
                lora[stem + '.lora_B.weight'] = torch.randn(6, 2)
            save_file(lora, str(adapter / 'adapter_model.safetensors'))
            (adapter / 'adapter_config.json').write_text(json.dumps({'r': 2, 'lora_alpha': 4}))
            vm.merge(argparse.Namespace(model_dir=str(base), adapter=str(adapter), out=str(out)))
            merged = {**load_file(str(out / 'model-00001-of-00002.safetensors')),
                      **load_file(str(out / 'model-00002-of-00002.safetensors'))}
            self.assertEqual(set(merged), set(tensors))
            self.assertTrue((out / 'config.json').exists() and (out / 'tokenizer.json').exists())
            for i in (1, 11):
                name = f'{prefix}layers.{i}.self_attn.q_proj.weight'
                stem = f'base_model.model.model.language_model.layers.{i}.self_attn.q_proj'
                expected = (tensors[name].float() + 2.0 * lora[stem + '.lora_B.weight'] @ lora[stem + '.lora_A.weight'])
                torch.testing.assert_close(merged[name].float(), expected.to(torch.bfloat16).float())
            for name in ('vision_tower.transformer.layers.1.attention.q_proj.weight', 'lm_head.weight'):
                self.assertTrue(torch.equal(merged[name], tensors[name]))

    def test_merge_new_style_names(self):
        self.check('model.language_model.')

    def test_merge_legacy_names(self):
        self.check('language_model.model.')


if __name__ == '__main__':
    unittest.main()
