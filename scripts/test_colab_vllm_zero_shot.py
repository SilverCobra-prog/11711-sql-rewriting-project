from types import SimpleNamespace
import unittest

from colab_vllm_zero_shot import dispatch, encode_prompt


class FakeEngine:
    _zero_shot_sampling = object()

    def __init__(self):
        self.active = []; self.admitted = []; self.peak = 0; self.partial = True

    def add_request(self, key, prompt, sampling):
        self.active.append(key); self.admitted.append((key, prompt))
        self.peak = max(self.peak, len(self.active))

    def step(self):
        if self.partial:
            self.partial = False
            return [SimpleNamespace(request_id=k, finished=False) for k in self.active]
        return [SimpleNamespace(request_id=self.active.pop(), finished=True)] if self.active else []


class DispatchTests(unittest.TestCase):
    def test_explicit_flat_token_ids_with_new_tokenizer_defaults(self):
        class Tokenizer:
            def apply_chat_template(self, messages, **kwargs):
                self.kwargs = kwargs
                return [11, 12, 13] if kwargs.get('return_dict') is False else {'input_ids': [11, 12, 13]}
        tokenizer = Tokenizer()
        self.assertEqual(encode_prompt(tokenizer, {'request': {'messages': [{'role': 'user', 'content': 'SQL'}]}}), [11, 12, 13])
        self.assertFalse(tokenizer.kwargs['enable_thinking'])
        self.assertTrue(tokenizer.kwargs['add_generation_prompt'])

    def test_overlong_input_is_rejected_instead_of_truncated(self):
        class Tokenizer:
            def apply_chat_template(self, *args, **kwargs): return [11] * 30000
        with self.assertRaisesRegex(ValueError, 'context budget'):
            encode_prompt(Tokenizer(), {'request': {'messages': []}})

    def test_four_slots_out_of_order_completions_and_one_admission_per_input(self):
        engine = FakeEngine(); started = []; finished = []
        pending = [({'request_key': str(i)}, [i, i + 1]) for i in range(11)]
        interrupted = dispatch(engine, pending, lambda r: started.append(r['request_key']),
            lambda r, o: finished.append((r['request_key'], o.request_id)), 4)
        self.assertFalse(interrupted)
        self.assertEqual(engine.peak, 4)
        self.assertEqual(len(engine.admitted), 11)
        self.assertEqual(started, [str(i) for i in range(11)])
        self.assertEqual({a for a, b in finished}, set(started))
        self.assertTrue(all(a == b for a, b in finished))
        self.assertEqual([p for _, p in engine.admitted], [{'prompt_token_ids': ids} for _, ids in pending])

    def test_stop_drains_active_requests_without_starting_more(self):
        engine = FakeEngine(); stopped = [False]; finished = []
        pending = [({'request_key': str(i)}, [i]) for i in range(11)]
        def done(row, output):
            finished.append(row['request_key']); stopped[0] = True
        interrupted = dispatch(engine, pending, lambda r: None, done, 4, lambda: stopped[0])
        self.assertTrue(interrupted)
        self.assertEqual(len(engine.admitted), 4)
        self.assertEqual(len(finished), 4)
        self.assertFalse(engine.active)


if __name__ == '__main__': unittest.main()
