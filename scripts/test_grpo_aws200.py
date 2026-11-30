import multiprocessing as mp
from pathlib import Path
import tempfile
import time
import unittest

from grpo_aws200 import ARMS,EVALUATIONS,COMPAT,MeasurementGate
from grpo_common import BASE,read_jsonl,held_out_signatures,assert_no_held_out_overlap
from grpo_small_common import load_frozen


def exclusive_interval(path,events):
    with MeasurementGate(path):
        events.put(('start',time.monotonic()));time.sleep(.15);events.put(('end',time.monotonic()))


class AwsPilotTests(unittest.TestCase):
    def test_unique_training_budget_and_unlimited_project_runtime(self):
        self.assertEqual(len(ARMS),4)
        self.assertTrue(all(a['unique_training_prompts']==200 and a['train_hours']==0 for a in ARMS))
        self.assertEqual([a['steps'] for a in ARMS],[50,50,100,50])
        self.assertEqual(sum(4*a['steps']*a['generations'] for a in ARMS),4000)
        self.assertTrue(any('step50-adapter' in (e['adapter'] or '') for e in EVALUATIONS))

    def test_compatibility_covers_both_generation_group_sizes(self):
        self.assertEqual([a['generations'] for a in COMPAT],[3,8])
        self.assertTrue(all(a['steps']==2 and a['unique_training_prompts']==8 and a['train_hours']==0 for a in COMPAT))

    def test_benchmark_rewrites_keep_the_requested_four_times_cutoff(self):
        from unittest.mock import patch
        import evaluate_grpo_small as evaluator
        observed=[]
        def run(cur,sql,limit):
            observed.append((sql,limit))
            return [(1,)],.1 if sql=='original' else .2
        with patch.object(evaluator.env,'_run',run):result=evaluator.paired(None,'original','rewrite')
        self.assertEqual(result['speedup'],.5)
        self.assertTrue(all(abs(limit-.4)<1e-9 for sql,limit in observed if sql=='rewrite'))

    def test_frozen_train_and_validation_are_disjoint_from_all_test_families(self):
        manifest,train,val=load_frozen(BASE/'grpo/aws200-v1')
        self.assertEqual((len(train),len(val)),(200,32))
        self.assertEqual(len({r['query_index'] for r in train}),200)
        for kind in ['tpch','tpcds']:self.assertEqual(sum(r['schema']==kind for r in train),100)
        self.assertTrue(all(r['split']=='train' for r in train))
        self.assertTrue(all(.01<=r['selection_timing_seconds']<=1 for r in train))
        assert_no_held_out_overlap(train,held_out_signatures(val+read_jsonl(BASE/'splits/v1/test.jsonl')),'validation/test')

    def test_measurement_gate_is_reentrant_and_excludes_other_processes(self):
        context=mp.get_context('spawn')
        with tempfile.TemporaryDirectory() as temporary:
            path=str(Path(temporary)/'measurement.lock');gate=MeasurementGate(path)
            with gate:
                with gate.hold():
                    with gate:pass
            events=context.Queue()
            with gate.hold():
                child=context.Process(target=exclusive_interval,args=(path,events));child.start()
                time.sleep(.1)
                self.assertTrue(events.empty())
            child.join(timeout=5);self.assertEqual(child.exitcode,0)
            self.assertEqual(events.get(timeout=1)[0],'start');self.assertEqual(events.get(timeout=1)[0],'end')

    def test_training_role_is_scoped_to_the_exact_job_and_artifact_prefix(self):
        from launch_grpo_aws200 import role_documents,ACCOUNT,REGION,BUCKET
        trust,policy=role_documents('qwen-grpo200-unit','experiments/unit')
        self.assertEqual(trust['Statement'][0]['Condition']['ArnLike']['aws:SourceArn'],
            f'arn:aws:sagemaker:{REGION}:{ACCOUNT}:training-job/qwen-grpo200-unit')
        object_statements=[r for r in policy['Statement'] if 's3:GetObject' in r['Action']]
        self.assertEqual(object_statements[0]['Resource'],f'arn:aws:s3:::{BUCKET}/experiments/unit/*')


if __name__=='__main__':unittest.main()
