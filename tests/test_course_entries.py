import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.aligner_improved import align
from src.entity_extractor import extract_mentions


ROOT = Path(__file__).resolve().parents[1]


class CourseEntryTests(unittest.TestCase):
    def run_cli(self, *args, cwd):
        return subprocess.run(
            [sys.executable, '-B', str(ROOT / 'main.py'), *map(str, args)],
            cwd=cwd,
            capture_output=True,
            text=True,
        )

    def test_legacy_extract_and_align_accept_company_without_stock_code(self):
        company = {
            'entity_id': '914200001775644500',
            'standard_name': '三环集团有限公司',
            'security_code': None,
        }
        kb = {'entities': [company]}

        self.assertEqual(align(company['standard_name'], '', kb)['decision'], company['entity_id'])
        self.assertEqual(extract_mentions(company['standard_name'], kb)[0]['entity_id'], company['entity_id'])

    def test_legacy_align_does_not_return_smic_subsidiary_credit_code(self):
        run = self.run_cli('align', '--mention', '688981.SH', cwd=ROOT)

        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)['decision'], '688981.SH')

    def test_legacy_workbook_rebuild_leaves_course_snapshot_unchanged(self):
        from unittest.mock import patch

        from src import data_collector
        from src.common import COURSE_KB_PATH

        before = COURSE_KB_PATH.read_bytes()
        with TemporaryDirectory() as directory:
            legacy_path = Path(directory) / 'reference_kb.json'
            inputs = ([{'security_code': '002156.SZ', 'aliases': []}], [])
            with (
                patch.object(data_collector, 'KB_PATH', legacy_path),
                patch.object(data_collector, '_workbook_entities', return_value=inputs),
            ):
                data_collector.build_reference_kb(Path('unused.xlsx'))
            self.assertEqual(len(json.loads(legacy_path.read_bytes())['entities']), 1)
        self.assertEqual(COURSE_KB_PATH.read_bytes(), before)
