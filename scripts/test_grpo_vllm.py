import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from grpo_vllm import text_adapter_name, install_adapter_sync, audit_sync, validate_probe

try:
    import torch
    from safetensors.torch import load_file
except ImportError:
    torch = None


class AdapterNamesTests(unittest.TestCase):
    def test_map_only_text_actor_names_to_released_hf_layout(self):
        p = 'base_model.model.'
        self.assertEqual(text_adapter_name(p + 'model.layers.0.q_proj.lora_A.weight'),
                         p + 'model.language_model.layers.0.q_proj.lora_A.weight')
        for name in [p + 'model.language_model.layers.0.q_proj.lora_B.weight', p + 'lm_head.lora_B.weight']:
            self.assertEqual(text_adapter_name(name), name)
        for name in ['unknown.weight', p + 'visual.foo.lora_A.weight']:
            with self.assertRaises(ValueError): text_adapter_name(name)


@unittest.skipIf(torch is None, 'CPU torch/safetensors required')
class AdapterSyncTests(unittest.TestCase):
    def test_two_versions_reach_sampler_without_merging_or_changing_quantized_base(self):
        # Exercise the actual shim with mocked engine boundaries; no CUDA/vLLM is needed.
        class Config:
            use_dora = False
            bias = 'none'
            modules_to_save = None
            r = 16
            def to_dict(self): return {'r': 16, 'target_modules': {'q_proj'}}
        class Params4bit:
            def __init__(self):
                self.data = torch.tensor([1, 2], dtype=torch.uint8)
                self.quant_state = SimpleNamespace(as_dict=lambda **_: {'absmax': torch.tensor([2.]), 'code': torch.tensor([1.])})
        base = Params4bit()
        actor = SimpleNamespace(active_adapters=['default'], peft_config={'default': Config()},
                                named_parameters=lambda: [('model.weight', base)])
        state = {'base_model.model.model.layers.0.q_proj.lora_A.weight': torch.ones(2, 3),
                 'base_model.model.model.layers.0.q_proj.lora_B.weight': torch.zeros(3, 2)}
        events = []; loaded = {}; generated = []
        def add_lora(request):
            weights = load_file(str(Path(request.lora_path) / 'adapter_model.safetensors'))
            a = next(v for k,v in weights.items() if '.lora_A.' in k)
            b = next(v for k,v in weights.items() if '.lora_B.' in k)
            loaded[request.lora_int_id] = SimpleNamespace(loras={'q_proj': SimpleNamespace(lora_a=a, lora_b=b)})
            return True
        engine = SimpleNamespace(add_lora=add_lora,
            model_executor=SimpleNamespace(driver_worker=SimpleNamespace(model_runner=SimpleNamespace(
                lora_manager=SimpleNamespace(_adapter_manager=SimpleNamespace(get_adapter=lambda i: loaded.get(i)))))))
        class LLM:
            def __init__(self, **kwargs):
                self.llm_engine = engine
                self.kwargs = kwargs
            def sleep(self, level=1, **kwargs): events.append(('sleep', level))
            def wake_up(self, tags=None): events.append(('wake', tags))
            def reset_prefix_cache(self): events.append(('reset',))
            def generate(self, *args, **kwargs):
                generated.append(kwargs['lora_request'].lora_int_id)
                return [SimpleNamespace(outputs=[SimpleNamespace(token_ids=[1, 2])])]
        generation = ModuleType('trl.generation.vllm_generation')
        generation.LLM = LLM
        class Backend:
            def __init__(self):
                self.model = actor; self.mode = 'colocate'; self.tensor_parallel_size = 1
                self.accelerator = SimpleNamespace(num_processes=1)
                self.enable_sleep_mode = True
                self._init_vllm()
            def _init_vllm(self):
                self.llm = generation.LLM()
                self.llm.sleep(level=2)
                self._llm_weights_sleeping = True
            def sync_weights(self): raise AssertionError('Stock full-weight synchronization must never run')
        generation.VLLMGeneration = Backend
        package = ModuleType('trl.generation'); package.vllm_generation = generation
        peft = ModuleType('peft'); peft.get_peft_model_state_dict = lambda *_, **__: state
        request_module = ModuleType('vllm.lora.request')
        def request(name, i, path): return SimpleNamespace(lora_name=name, lora_int_id=i, lora_path=path)
        request_module.LoRARequest = request
        modules = {'trl.generation': package, 'trl.generation.vllm_generation': generation,
                   'peft': peft, 'vllm.lora.request': request_module}
        with tempfile.TemporaryDirectory() as temporary, patch.dict(sys.modules, modules), patch.object(torch.cuda, 'empty_cache'):
            run = Path(temporary)
            install_adapter_sync(run, audit_base=True)
            backend = Backend()
            self.assertTrue(backend.llm.kwargs['enable_lora'])
            self.assertEqual(events[0], ('sleep', 1))
            with self.assertRaisesRegex(RuntimeError, 'before adapter'):
                backend.llm.generate([])
            trainer = SimpleNamespace(vllm_generation=backend, state=SimpleNamespace(global_step=0))
            audit_sync(trainer, run)
            backend.sync_weights(); backend.llm.generate([])
            backend.llm.sleep(level=2)
            backend.sync_weights()  # Wake without a policy change reuses adapter 1.
            self.assertEqual(backend._grpo_sync_evidence['adapter_id'], 1)
            self.assertFalse(backend._grpo_sync_evidence['adapter_reloaded'])
            state[next(k for k in state if '.lora_B.' in k)].add_(.1)
            trainer.state.global_step = 1
            backend.sync_weights(); backend.llm.generate([])
            self.assertEqual(generated, [1, 2])
            self.assertTrue(validate_probe(run)['passed'])
            self.assertEqual(base.data.tolist(), [1, 2])
            base.data[0] = 99
            with self.assertRaisesRegex(RuntimeError, 'between optimizer'):
                backend.sync_weights()

    def test_rollout_comparison_never_batches_transformers_responses(self):
        from grpo_vllm import benchmark_rollouts
        class Batch(dict):
            def to(self, device):return self
        class Tokenizer:
            pad_token_id=0
            def apply_chat_template(self, prompt, **kwargs):return prompt
            def pad(self, value, **kwargs):return Batch(input_ids=torch.tensor(value['input_ids']))
        sizes=[];sleep=[]
        class Model:
            training=True
            def eval(self):self.training=False
            def train(self, value):self.training=value
            def generate(self, input_ids, max_new_tokens, **kwargs):
                sizes.append(input_ids.shape[0])
                if input_ids.shape[0]!=1:raise RuntimeError('L4 comparison batch exceeds memory')
                return torch.zeros((1,input_ids.shape[1]+max_new_tokens),dtype=torch.long)
        def generate(prompts, sampling_params, **kwargs):
            return [SimpleNamespace(outputs=[SimpleNamespace(token_ids=[0]*sampling_params.max_tokens)]) for _ in prompts]
        llm=SimpleNamespace(generate=generate,wake_up=lambda **kwargs:None,sleep=lambda **kwargs:sleep.append(kwargs))
        backend=SimpleNamespace(llm=llm,sync_weights=lambda:None,max_model_length=5120)
        trainer=SimpleNamespace(model=Model(),vllm_generation=backend,accelerator=SimpleNamespace(device='cpu'))
        module=ModuleType('vllm');module.SamplingParams=lambda **kwargs:SimpleNamespace(**kwargs)
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules,{'vllm':module}), \
                patch.object(torch.cuda,'synchronize'),patch.object(torch.cuda,'empty_cache'):
            result=benchmark_rollouts(trainer,Tokenizer(),[{'prompt':[1]*i} for i in range(1,5)],Path(directory))
        self.assertEqual(sizes,[1]*13)
        self.assertEqual(result['hf_microbatch_size'],1)
        self.assertEqual(result['completion_tokens_each_backend'],12*128)
        self.assertTrue(trainer.model.training)
        self.assertEqual(sleep,[{'level':1}])

    def test_probe_rejects_unchanged_or_unchecked_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            row = {'step': 0, 'adapter_id': 1, 'frozen_base_unchanged': None,
                   'policy_sha256': 'a', 'sampler_sample_sha256': 'b', 'sync_seconds': 1}
            (run / 'vllm-sync.jsonl').write_text(json.dumps(row) + '\n')
            (run / 'rollout_generation.jsonl').write_text(json.dumps({'adapter_id': 1, 'seconds': 1}) + '\n')
            with self.assertRaises(RuntimeError): validate_probe(run)


if __name__ == '__main__': unittest.main()
