import unittest
from blind_rewrite_pass import INSTRUCTION
from qwen_local_rewrite_pass import local_request,MODEL,REVISION


class LocalQwenTests(unittest.TestCase):
    def test_new_model_receives_only_fixed_prompt_and_sql_with_pinned_controls(self):
        sql='SELECT sum(x) FROM t'
        request=local_request(sql)
        self.assertEqual(request['messages'],[{'role':'user','content':INSTRUCTION+'\n<sql>\n'+sql+'\n</sql>'}])
        self.assertEqual(request['model_id'],MODEL)
        self.assertEqual(request['model_revision'],REVISION)
        self.assertEqual(request['temperature'],0.0)
        self.assertFalse(request['enable_thinking'])
        self.assertEqual(request['max_tokens'],8192)


if __name__=='__main__':unittest.main()
