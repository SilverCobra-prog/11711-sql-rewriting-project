import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import duckdb
from grpo_small_common import ARMS,EVALUATIONS,load_frozen,microbatch,speed_only_reward,install_measurement_audit
from grpo_common import ROOT,BASE,held_out_signatures,assert_no_held_out_overlap,read_jsonl


class SmallExperimentTests(unittest.TestCase):
    def test_colab_proxy_parameters_reach_websocket_without_replacing_other_auth(self):
        from colab_proxy_cli import proxy_auth
        from urllib.parse import urlsplit,parse_qs
        url,headers=proxy_auth('wss://runtime.example/api/kernels/k/channels?session_id=s&token=fake',{'Original':'preserved'})
        params=parse_qs(urlsplit(url).query)
        self.assertEqual(params['colab-runtime-proxy-token'],['fake'])
        self.assertEqual(params['session_id'],['s'])
        self.assertEqual(headers['Original'],'preserved')
        self.assertEqual(headers['X-Colab-Runtime-Proxy-Token'],'fake')
        untouched='wss://runtime.example/unrelated?token=fake'
        self.assertEqual(proxy_auth(untouched),(untouched,None))

    def test_predeclared_factor_comparisons_and_response_budget(self):
        self.assertEqual(len(EVALUATIONS),7)
        for arm in ARMS:
            batch,accumulation=microbatch(arm['generations'])
            self.assertEqual(batch*accumulation,4*arm['generations'])
            self.assertLessEqual(batch,4)
        self.assertEqual(sum(4*a['generations']*a['steps'] for a in ARMS),400)
        self.assertEqual(ARMS[0]['steps'],ARMS[1]['steps'])
        self.assertEqual(ARMS[2]['steps'],10)
        self.assertTrue(any('step5-adapter' in (r['adapter'] or '') for r in EVALUATIONS))

    def test_speed_reward_has_neutral_copy_and_bounded_monotone_signal(self):
        self.assertEqual(speed_only_reward(1,.1),0)
        self.assertEqual(speed_only_reward(1.05,.1),0)
        self.assertEqual(speed_only_reward(2,.1),1)
        self.assertEqual(speed_only_reward(.5,.1),-1)
        self.assertGreater(speed_only_reward(1.5,.1),0)
        self.assertLess(speed_only_reward(.7,.1),0)
        with self.assertRaises(ValueError):speed_only_reward(0,.1)

    def test_frozen_samples_use_the_right_splits_and_disjoint_families(self):
        manifest,train,val=load_frozen(BASE/'grpo/small-v1')
        self.assertEqual((len(train),len(val)),(40,32))
        for schema in ['tpch','tpcds']:
            self.assertEqual(sum(r['schema']==schema for r in train[:20]),10)
            self.assertEqual(sum(r['schema']==schema for r in val),16)
        self.assertTrue(all(r['split']=='train' for r in train))
        self.assertTrue(all(r['split']=='validation' for r in val))
        self.assertTrue(all(.05<=r['selection_timing_seconds']<=1 for r in train))
        self.assertEqual(len({r['leakage_group'] for r in val}),32)
        test=read_jsonl(BASE/'splits/v1/test.jsonl')
        assert_no_held_out_overlap(train,held_out_signatures(val+test),'validation/test')
        assert_no_held_out_overlap(val,held_out_signatures(train+test),'train/test')
        self.assertTrue(set(manifest['headroom_train_indices'])<=set(r['query_index'] for r in train))

    def test_tampered_frozen_inputs_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            source=BASE/'grpo/small-v1';target=Path(temporary)/'inputs';shutil.copytree(source,target)
            (target/'train.jsonl').write_text('{}\n')
            with self.assertRaisesRegex(ValueError,'changed'):load_frozen(target)

    def test_audit_preserves_execution_values_and_raw_profile(self):
        from types import SimpleNamespace
        fake=SimpleNamespace(_run=lambda *args: ([(1,)],.125),profile_json=lambda *args:{'cpu_time':.1,'children':[]})
        with tempfile.TemporaryDirectory() as temporary:
            install_measurement_audit(fake,temporary)
            self.assertEqual(fake._run(None,'SELECT 1',1), ([(1,)],.125))
            self.assertEqual(fake.profile_json(None,'SELECT 1',1)['cpu_time'],.1)
            record=json.loads((Path(temporary)/'executions.jsonl').read_text())
            self.assertEqual(record['execution_seconds'],.125)
            self.assertEqual(len(list(Path(temporary).glob('profile-*.json'))),1)

    def test_prompt_modes_preserve_complete_sql_without_schema_or_examples(self):
        from grpo_small_suite import messages
        class Tokenizer:
            def apply_chat_template(self,*args,**kwargs):return [1,2,3]
        row={'query_index':5,'sql':'SELECT 17 AS x'}
        sql,_=messages(Tokenizer(),row,'sql',{'5':'TABLE_SCAN rows=17'})
        profile,_=messages(Tokenizer(),row,'explain',{'5':'TABLE_SCAN rows=17'})
        self.assertIn(row['sql'],sql[0]['content']);self.assertIn(row['sql'],profile[0]['content'])
        self.assertNotIn('TABLE_SCAN',sql[0]['content']);self.assertIn('TABLE_SCAN',profile[0]['content'])
        self.assertNotIn('Schema:',profile[0]['content'])


if __name__=='__main__':unittest.main()
