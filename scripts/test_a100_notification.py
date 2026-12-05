import unittest

from notify_a100_allocation import notification


class NotificationTests(unittest.TestCase):
    def test_waiting_does_not_claim_allocation(self):
        self.assertIsNone(notification({'status': 'requesting_a100', 'gpu_allocated': False}))
        self.assertIsNone(notification({'status': 'waiting_to_retry_a100', 'gpu_allocated': False}))
        self.assertIsNone(notification({'status': 'requesting_a100', 'gpu_allocated': True, 'hardware': 'L4'}))

    def test_confirmed_hardware_and_probe_outcome_have_distinct_messages(self):
        state = {'status': 'a100_allocated_running_probe', 'gpu_allocated': True,
                 'hardware': 'NVIDIA A100-SXM4-40GB, 40960 MiB'}
        self.assertEqual(notification(state)[0], 'A100 acquired')
        self.assertIn('completed', notification({**state, 'status': 'probe_complete_gpu_released'})[1])
        self.assertIn('needs attention', notification({**state, 'status': 'needs_attention_after_allocation'})[0])
        self.assertEqual(notification({'status': 'needs_attention', 'gpu_allocated': False})[0],
                         'A100 retries need attention')


if __name__ == '__main__':
    unittest.main()
