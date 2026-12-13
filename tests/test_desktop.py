import csv
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DesktopTests(unittest.TestCase):
    def run_desktop(self, home, *args):
        run = subprocess.run(
            [sys.executable, '-B', *args], cwd=ROOT,
            env={**os.environ, 'FIN_ENTITY_HOME': str(home)},
            capture_output=True, text=True,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        return run

    def test_import_is_read_only_and_self_test_uses_bundled_data(self):
        with TemporaryDirectory() as folder:
            home = Path(folder) / '项目数据'
            self.run_desktop(home, '-c', 'import desktop_app')
            self.assertFalse(home.exists())
            self.run_desktop(home, 'desktop_app.py', '--self-test')
            report = json.loads((home / 'exe_self_test.json').read_text(encoding='utf-8'))
            self.assertTrue(report['success'])
            self.assertEqual((report['entities'], report['samples']), (51, 116))
            self.assertEqual((report['labeled_count'], report['pending_count']), (85, 2))
            self.assertEqual(report['duplicate_count'], 29)
            self.assertEqual(Path(report['home']), home)
            self.assertTrue((home / 'data/identity_registry.json').is_file())
            self.assertFalse((home / 'data/processed/evaluation.json').exists())

    def test_upgrade_keeps_user_aliases_imports_and_a_recoverable_backup(self):
        with TemporaryDirectory() as folder:
            home = Path(folder)
            kb_path = home / 'data/reference_kb.json'
            kb_path.parent.mkdir()
            original = json.loads((ROOT / 'data/reference_kb.json').read_text(encoding='utf-8'))
            issuer = next(e for e in original['entities'] if e['security_code'] == '688981.SH')
            issuer['entity_id'] = '91310115754792112E'
            issuer['aliases'].append('人工补录')
            kb_path.write_text(json.dumps(original), encoding='utf-8')
            old = kb_path.read_bytes()
            sources = home / 'data/social_credit_code_sources.csv'
            sources.write_text(
                'security_code,entity_name,social_credit_code,status,user_notes\n'
                '688981.SH,中芯国际,91310115754792112E,verified_public_source,保留备注\n',
                encoding='utf-8-sig',
            )
            imported = home / 'benchmark/alignment_test_set.json'
            imported.parent.mkdir()
            user_data = json.dumps([dict(sample_id='a', mention_a='甲方', mention_b='乙方', gold_same=None)])
            imported.write_text(user_data, encoding='utf-8')
            self.run_desktop(home, 'desktop_app.py', '--self-test')
            migrated = json.loads(kb_path.read_text(encoding='utf-8'))
            entity = next(e for e in migrated['entities'] if e['entity_id'] == 'org-0006')
            self.assertIsNone(entity['unified_social_credit_code'])
            self.assertIn('人工补录', entity['aliases'])
            with sources.open(encoding='utf-8-sig', newline='') as stream:
                source = next(csv.DictReader(stream))
            self.assertEqual(source['social_credit_code'], '')
            self.assertEqual(source['user_notes'], '保留备注')
            self.assertEqual(imported.read_text(encoding='utf-8'), user_data)
            report = json.loads((home / 'exe_self_test.json').read_text(encoding='utf-8'))
            self.assertEqual((report['samples'], report['pending_count']), (1, 1))
            self.run_desktop(home, 'desktop_app.py', '--self-test')
            backups = list((home / 'backups').rglob('reference_kb.json'))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), old)
            self.assertEqual(len(list((home / 'backups').rglob('social_credit_code_sources.csv'))), 1)

    def test_shared_resolver_returns_review_for_ambiguous_pair(self):
        from desktop_app import compare_mentions
        from src.knowledge import load_full_kb
        kb = load_full_kb()
        report = compare_mentions('通富微电', '002156.SZ', '', kb)
        self.assertEqual(report['verdict'], '同一主体')
        self.assertEqual(report['a']['entity_id'], 'org-0001')
        ambiguous = compare_mentions('三环集团', '三环集团', '', kb)
        self.assertEqual(ambiguous['verdict'], '证据不足，待复核')
        self.assertEqual(ambiguous['b']['status'], 'NEEDS_REVIEW')

    def test_batch_uses_selected_snapshot_and_protects_input(self):
        from desktop_app import batch_file
        from src.common import DEMO_MENTIONS_PATH, load_course_kb
        from src.knowledge import load_full_kb
        with TemporaryDirectory() as folder:
            result = Path(folder) / 'result.json'
            for kb, expected in [(load_course_kb(), 'UNMATCHED'), (load_full_kb(), 'ALIGNED')]:
                message = batch_file(DEMO_MENTIONS_PATH, result, kb)
                self.assertIn(kb['snapshot_version'], message)
                rows = json.loads(result.read_text(encoding='utf-8'))
                self.assertEqual(next(r for r in rows if r['mention_id'] == 'D06')['status'], expected)
            before = result.read_bytes()
            with self.assertRaisesRegex(ValueError, '覆盖'):
                batch_file(result, result, kb)
            self.assertEqual(before, result.read_bytes())
