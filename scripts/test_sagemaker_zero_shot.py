import json
from pathlib import Path
import tempfile
import unittest

from sagemaker_zero_shot import BASE, parse_stream, prepare, request_for


class StreamTests(unittest.TestCase):
    def test_split_utf8_and_finish_usage(self):
        chunks = [
            {'choices': [{'index': 0, 'delta': {'content': "SELECT 'é'"}, 'finish_reason': None}]},
            {'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]},
            {'choices': [], 'usage': {'prompt_tokens': 30, 'completion_tokens': 5}},
        ]
        raw = ''.join('data: ' + json.dumps(x, ensure_ascii=False) + '\n\n' for x in chunks).encode() + b'data: [DONE]\n\n'
        events = [{'PayloadPart': {'Bytes': raw[i:i+1]}} for i in range(len(raw))]
        result = parse_stream(events)
        self.assertEqual(result['content'], "SELECT 'é'")
        self.assertEqual(result['finish_reason'], 'stop')
        self.assertEqual(result['usage']['completion_tokens'], 5)
        self.assertIsNone(result['stream_error'])

    def test_stream_failure_keeps_partial_text(self):
        chunk = {'choices': [{'delta': {'content': 'SELECT '}}]}
        result = parse_stream([{'PayloadPart': {'Bytes': ('data: ' + json.dumps(chunk) + '\n\n').encode()}},
                               {'ModelStreamError': {'ErrorCode': 'StreamBroken'}}])
        self.assertEqual(result['content'], 'SELECT ')
        self.assertIsNotNone(result['stream_error'])
        self.assertIsNone(result['finish_reason'])

    def test_tool_calls_are_flagged(self):
        chunk = {'choices': [{'delta': {'tool_calls': [{'name': 'execute_sql'}]}, 'finish_reason': 'tool_calls'}]}
        result = parse_stream([{'PayloadPart': {'Bytes': ('data: ' + json.dumps(chunk) + '\n\n').encode()}}])
        self.assertTrue(result['stream_error'])

    def test_zero_shot_request_has_only_one_sql_message(self):
        sql = 'SELECT 1;'
        request = request_for(sql)
        self.assertEqual(len(request['messages']), 1)
        self.assertEqual(request['messages'][0]['role'], 'user')
        self.assertTrue(request['messages'][0]['content'].endswith('<sql>\n' + sql + '\n</sql>'))
        self.assertFalse(request['chat_template_kwargs']['enable_thinking'])
        self.assertNotIn('tools', request)

    def test_prepared_population_is_exactly_the_heldout_union(self):
        def indices(name):
            return {json.loads(line)['query_index'] for line in (BASE / 'splits/v1' / name).read_text().splitlines()}
        with tempfile.TemporaryDirectory() as directory:
            inputs, requests, receipt = prepare(Path(directory))
        selected = {row['query_index'] for row in inputs}
        self.assertEqual(selected, indices('test.jsonl'))
        self.assertFalse(selected & indices('train.jsonl'))
        self.assertFalse(selected & indices('validation.jsonl'))
        self.assertEqual(receipt['queries'], 1121)
        self.assertEqual(len(requests), 1114)


if __name__ == '__main__':
    unittest.main()
