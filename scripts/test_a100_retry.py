import unittest

from retry_colab_a100_probe import allocation_retryable


class AllocationRetryTests(unittest.TestCase):
    def test_retries_only_failed_allocations(self):
        self.assertTrue(allocation_retryable('Creating session\nService Unavailable'))
        self.assertFalse(allocation_retryable('Session READY\nService Unavailable'))
        self.assertFalse(allocation_retryable('Session READY\nCUDA out of memory'))
        self.assertFalse(allocation_retryable('Authentication failed'))
        self.assertFalse(allocation_retryable(''))


if __name__ == '__main__':
    unittest.main()
