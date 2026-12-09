import unittest
from grpo_generation_memory import install_serial_transformers_generation


class GenerationMemoryTests(unittest.TestCase):
    def test_serializes_transformers_but_preserves_group_order_and_vllm_batching(self):
        class Trainer:
            use_vllm = False

            def __init__(self):
                self.calls = []

            def _generate_single_turn(self, ids, images, fields, generations, has_images=False):
                self.calls.append(ids)
                return [prompt + [99] for prompt in ids], None, None

        install_serial_transformers_generation(Trainer)
        install_serial_transformers_generation(Trainer)
        trainer = Trainer()
        ids = [[1], [2, 3], [4], [5]]
        result = trainer._generate_single_turn(ids, None, {}, 4)
        self.assertEqual(result, ([[1, 99], [2, 3, 99], [4, 99], [5, 99]], None, None))
        self.assertEqual(trainer.calls, [[[1]], [[2, 3]], [[4]], [[5]]])
        trainer.calls.clear()
        trainer.use_vllm = True
        trainer._generate_single_turn(ids, None, {}, 4)
        self.assertEqual(trainer.calls, [ids])


if __name__ == '__main__':
    unittest.main()
