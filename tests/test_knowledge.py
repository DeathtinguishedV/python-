import json
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src import data_collector
from src.common import KB_PATH, RAW, load_course_kb
from src.resolver import resolve_mention


class FullKnowledgeTests(unittest.TestCase):
    def test_course_ids_survive_expansion_and_identity_fields_are_separate(self):
        from src.knowledge import load_full_kb, lookup_id

        full = load_full_kb()
        companies = {e['entity_id']: e for e in full['entities']}
        course = load_course_kb()
        self.assertEqual(len(full['entities']), 51)
        self.assertEqual(len(companies), 51)
        self.assertNotEqual(full['snapshot_version'], course['snapshot_version'])
        self.assertEqual(sum(bool(e['unified_social_credit_code']) for e in companies.values()), 48)
        for row in companies.values():
            self.assertRegex(row['entity_id'], r'^org-\d{4}$')
            self.assertTrue(row['sources'])
            for field in ('entity_id', 'security_code', 'unified_social_credit_code'):
                if row[field]:
                    self.assertEqual(lookup_id(full, row[field]), row['entity_id'])
        for e in course['entities']:
            actual = companies[e['entity_id']]
            for key in ('standard_name', 'security_code', 'unified_social_credit_code', 'evidence_terms'):
                self.assertEqual(actual[key], e[key])
            for source in e['sources']:
                self.assertIn(source, actual['sources'])
        self.assertEqual(resolve_mention('三环集团', '地址位于武汉市。', full)['entity_id'], 'org-0003')
        self.assertEqual(resolve_mention('三环集团', '', full)['status'], 'NEEDS_REVIEW')
        self.assertEqual(resolve_mention('明阳', '', full)['status'], 'NEEDS_REVIEW')
        self.assertEqual(resolve_mention('北方华创科技集团股份有限公司', '', course)['status'], 'UNMATCHED')
        self.assertEqual(resolve_mention('北方华创科技集团股份有限公司', '', full)['status'], 'ALIGNED')
        self.assertEqual(resolve_mention('中科曙光', '', full)['entity_id'], lookup_id(full, '603019.SH'))

    def test_migration_corrects_old_subsidiary_code_without_editing_input(self):
        from src.knowledge import lookup_id, upgrade_kb

        legacy = json.loads(KB_PATH.read_text(encoding='utf-8'))
        issuer = next(row for row in legacy['entities'] if row['security_code'] == '688981.SH')
        issuer.update(entity_id='91310115754792112E', entity_id_status='verified_public_source',
                      entity_id_source_url='outdated')
        migrated = upgrade_kb(legacy)
        self.assertEqual(issuer['entity_id'], '91310115754792112E')
        self.assertIsNone(lookup_id(migrated, '91310115754792112E'))
        self.assertEqual(lookup_id(migrated, '688981.SH'), 'org-0006')
        actual = next(e for e in migrated['entities'] if e['entity_id'] == 'org-0006')
        self.assertIsNone(actual['unified_social_credit_code'])
        self.assertNotEqual(actual['entity_id_source_url'], 'outdated')
        self.assertEqual(actual['entity_id_status'], 'not_applicable_foreign_registered')
        self.assertEqual(migrated, upgrade_kb(migrated))
        legacy['entities'].reverse()
        self.assertEqual(migrated, upgrade_kb(legacy))

    def test_conflicting_identity_and_duplicate_rows_are_not_silently_merged(self):
        from src.knowledge import upgrade_kb

        legacy = json.loads(KB_PATH.read_text(encoding='utf-8'))
        legacy['entities'].append(legacy['entities'][0])
        with self.assertRaisesRegex(ValueError, '重复'):
            upgrade_kb(legacy)
        legacy['entities'].pop()
        legacy['entities'][0]['entity_id'] = legacy['entities'][1]['entity_id']
        with self.assertRaisesRegex(ValueError, '冲突'):
            upgrade_kb(legacy)

    @unittest.skipUnless(find_spec('openpyxl'), '需要 openpyxl 读取工作簿')
    def test_real_rebuild_preserves_every_curated_row_and_source(self):
        from src.knowledge import load_full_kb

        original = json.loads(KB_PATH.read_text(encoding='utf-8'))
        original['entities'][0].update(registered_region='南通', executives=['人工核验'], aliases=['手工别名'])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'reference_kb.json'
            path.write_text(json.dumps(original), encoding='utf-8')
            with patch.object(data_collector, 'KB_PATH', path):
                rebuilt = data_collector.build_reference_kb(
                    RAW / '企业实体对齐名单筛选.xlsx',
                    [{'entity_code': '002156', 'entity_name': '<em>通富微电</em>', 'registered_region': '其他'}],
                )
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), rebuilt)
            self.assertEqual(len(load_full_kb(path)['entities']), 51)
        by_name = {e['standard_name']: e for e in rebuilt['entities']}
        self.assertEqual(len(by_name), 51)
        self.assertEqual(original['entity_id_verification'], rebuilt['entity_id_verification'])
        for row in original['entities']:
            new = by_name[row['standard_name']]
            for field, value in row.items():
                if field == 'aliases':
                    self.assertTrue(set(value) <= set(new[field]))
                else:
                    self.assertEqual(new[field], value)
        self.assertIn('中科曙光', by_name['曙光信息产业股份有限公司']['aliases'])

    def test_conflicting_workbook_does_not_overwrite_previous_file(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'reference_kb.json'
            before = KB_PATH.read_bytes()
            path.write_bytes(before)
            rows = [{'security_code': '002156.SZ', 'standard_name': '不同公司', 'aliases': []}]
            with (patch.object(data_collector, 'KB_PATH', path),
                  patch.object(data_collector, '_workbook_entities', return_value=(rows, []))):
                with self.assertRaisesRegex(ValueError, '冲突'):
                    data_collector.build_reference_kb(Path('unused.xlsx'))
            self.assertEqual(path.read_bytes(), before)

    @unittest.skipUnless(find_spec('openpyxl'), '需要 openpyxl 读取工作簿')
    def test_collection_includes_both_members_of_pairs(self):
        from financial_text_pipeline import collection_targets, read_workbook

        targets, pairs, _ = read_workbook(RAW / '企业实体对齐名单筛选.xlsx')
        scope = collection_targets(targets, pairs)
        master = json.loads(KB_PATH.read_text(encoding='utf-8'))
        listed = {e['security_code'][:6] for e in master['entities'] if e['security_code']}
        self.assertEqual(set(scope), listed)
        self.assertEqual(scope['603019']['short'], '中科曙光')
        self.assertEqual(len(collection_targets(targets, [])), 13)

    def test_numbers_in_fund_amounts_are_not_ticker_features(self):
        from financial_text_pipeline import extract_features

        text = '金额为002156元，凭单号90021567。股票代码为300408，002371.SZ。'
        features = extract_features({'clean_text': text}, [], ['002156', '002371', '300408'])
        self.assertEqual(features['ticker_mentions'], ['002371', '300408'])

    def test_cninfo_processes_entire_final_page_within_limit(self):
        from financial_text_pipeline import fetch_cninfo

        page = {'hasMore': False, 'announcements': [
            {'announcementTitle': f'公告{i}', 'adjunctUrl': f'test{i}.pdf'} for i in range(5)]}
        with (patch('financial_text_pipeline.http_json', return_value=page) as http,
              patch('financial_text_pipeline.fetch_pdf_text', return_value=('正文', 'pdf_text'))):
            result = fetch_cninfo('002156', 'id', '公司', '2026-01-01', '2026-12-06', 3)
        http.assert_called_once()
        self.assertEqual([r['title'] for r in result], ['公告0', '公告1', '公告2'])
