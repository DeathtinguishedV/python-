import json
import subprocess
import sys
import unittest
from pathlib import Path

from src.agent import call_tool
from src.common import load_course_kb
from src.knowledge import load_full_kb


class AgentToolsTests(unittest.TestCase):
    def test_disambiguate_and_reuse_across_documents(self):
        kb = load_full_kb()
        result = call_tool('resolve_entity', {'mention': '三环集团', 'source_doc': '公告一'}, kb)
        self.assertEqual(result['next_action'], 'request_context')
        self.assertEqual(result['entity_id'], '')
        self.assertEqual(len(result['candidates']), 2)
        resolved = call_tool('resolve_entity', {'mention': '三环集团', 'source_doc': '公告一',
                                                'context': '公司注册地址在武汉市。'}, kb)
        self.assertEqual(resolved['entity_id'], 'org-0003')
        self.assertEqual(resolved['next_action'], 'use_entity')
        other = call_tool('resolve_entity', {'mention': '三环集团有限公司', 'source_doc': '公告二'}, kb)
        self.assertEqual(resolved['entity_id'], other['entity_id'])
        self.assertEqual(resolved['snapshot_version'], kb['snapshot_version'])
        details = call_tool('lookup_entity', {'identifier': other['entity_id']}, kb)
        self.assertTrue(details['entity']['sources'])
        self.assertEqual(details['entity']['standard_name'], '三环集团有限公司')

    def test_unknown_or_conflicting_identifiers_do_not_auto_link(self):
        kb = load_course_kb()
        result = call_tool('resolve_entity', {'mention': '三环集团', 'stock_code': '300408.SZ',
                                              'credit_code': '914200001775644500'}, kb)
        self.assertEqual(result['next_action'], 'human_review')
        self.assertEqual(call_tool('resolve_entity', {'mention': '北方华创'}, kb)['next_action'], 'search_reference')
        self.assertIsNone(call_tool('lookup_entity', {'identifier': '91310115754792112E'}, kb)['entity'])
        with self.assertRaises(ValueError):
            call_tool('resolve_entity', {'mention': '甲', 'entity_id': 'org-0001'}, kb)

    def test_jsonl_stream_recovers_from_bad_requests(self):
        lines = ['{}', '{"name":"resolve_entity","arguments":{"mention":"通富微电"}}',
                 '{"name":"lookup_entity","arguments":{"identifier":"002156.SZ"}}']
        run = subprocess.run([sys.executable, '-m', 'src.agent'], cwd=Path(__file__).resolve().parents[1],
                             input='\n'.join(lines), encoding='utf-8', capture_output=True, check=True)
        error, a, b = map(json.loads, run.stdout.splitlines())
        self.assertIn('error', error)
        self.assertEqual(a['entity_id'], b['entity']['entity_id'])

    def test_duplicate_fields_and_invalid_unicode_do_not_corrupt_the_stream(self):
        bad = [
            '{"name":"resolve_entity","arguments":{"mention":"三环集团","mention":"通富微电"}}'.encode(),
            br'{"name":"resolve_entity","arguments":{"mention":"X","source_doc":"\ud800"}}',
            b'\xff',
        ]
        good = '{"name":"resolve_entity","arguments":{"mention":"通富微电"}}'.encode()
        run = subprocess.run([sys.executable, '-m', 'src.agent'], cwd=Path(__file__).resolve().parents[1],
                             input=b'\n'.join([*bad, good]), capture_output=True, check=True)
        *errors, resolved = map(json.loads, run.stdout.splitlines())
        self.assertEqual(len(errors), len(bad))
        self.assertTrue(all('error' in result for result in errors))
        self.assertEqual(resolved['entity_id'], 'org-0001')
        with self.assertRaises(ValueError):
            call_tool('resolve_entity', {'mention': '通富微电', 'source_doc': '\ud800'}, load_course_kb())
