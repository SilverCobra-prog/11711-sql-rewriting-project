import json
from pathlib import Path
import tempfile
import unittest
from reward_pilot_resume import trim_history


class ResumeHistoryTests(unittest.TestCase):
    def test_discards_only_diagnostics_after_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            log = root / 'training_log.jsonl'
            log.write_text(''.join(json.dumps({'step': step}) + '\n' for step in [1, 2]))
            journal = root / 'final_rewards_rank0.jsonl'
            journal.write_text(''.join(json.dumps({'id': i}) + '\n' for i in range(20)))
            trim_history(root, 1)
            self.assertEqual([json.loads(l)['step'] for l in log.read_text().splitlines()], [1])
            self.assertEqual([json.loads(l)['id'] for l in journal.read_text().splitlines()], list(range(16)))

    def test_rejects_missing_completed_trajectory_history(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'final_rewards_rank0.jsonl').write_text('{}\n')
            with self.assertRaises(ValueError):
                trim_history(folder, 1)


if __name__ == '__main__':
    unittest.main()
