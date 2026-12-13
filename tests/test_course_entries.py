import csv
import json
import subprocess
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from src.aligner_improved import align
from src.entity_extractor import extract_mentions


ROOT = Path(__file__).resolve().parents[1]


class CourseEntryTests(unittest.TestCase):
    def test_desktop_home_keeps_bundled_web_examples_and_course_benchmark(self):
        import os
        import runpy
        from unittest.mock import patch

        with TemporaryDirectory() as folder, patch.dict(os.environ, {'FIN_ENTITY_HOME': folder}):
            paths = runpy.run_path(str(ROOT / 'src/common.py'))
            self.assertEqual(paths['KB_PATH'], Path(folder) / 'data/reference_kb.json')
            self.assertEqual(paths['BENCHMARK_PATH'], Path(folder) / 'benchmark/alignment_test_set_verified.json')
            self.assertEqual(paths['MENTION_BENCHMARK_PATH'], ROOT / 'benchmark/mention_eval.csv')
            self.assertEqual(paths['DEMO_MENTIONS_PATH'], ROOT / 'demo/mentions.csv')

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

    def test_batch_command_runs_from_outside_project_and_preserves_codes(self):
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / 'input.csv'
            output_path = Path(directory) / 'aligned.csv'
            input_path.write_text(
                'mention_id,source_doc,mention,stock_code\n1,doc1,通富微电,002156\n',
                encoding='utf-8',
            )

            run = self.run_cli('align-batch', '--input', input_path, '--output', output_path, cwd=directory)

            self.assertEqual(run.returncode, 0, run.stderr)
            with output_path.open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[0]['stock_code'], '002156')
            self.assertEqual(rows[0]['entity_id'], 'org-0001')
            self.assertEqual(rows[0]['status'], 'ALIGNED')
            self.assertTrue(json.loads(rows[0]['evidence']))

    def test_invalid_csv_does_not_overwrite_output(self):
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / 'input.csv'
            output_path = Path(directory) / 'aligned.csv'
            input_path.write_text('mention_id,source_doc,mention\n1,doc1,\n', encoding='utf-8')
            output_path.write_text('existing', encoding='utf-8')

            run = self.run_cli('align-batch', '--input', input_path, '--output', output_path, cwd=directory)

            self.assertNotEqual(run.returncode, 0)
            self.assertIn('mention', run.stderr)
            self.assertEqual(output_path.read_text(encoding='utf-8'), 'existing')

    def test_pending_corpus_reports_readiness_without_formal_scores(self):
        with TemporaryDirectory() as directory:
            output_path = Path(directory) / 'evaluation.json'

            run = self.run_cli('evaluate-mentions', '--output', output_path, cwd=directory)

            self.assertEqual(run.returncode, 0, run.stderr)
            report = json.loads(output_path.read_text(encoding='utf-8'))
            self.assertEqual(report['verified_count'], 0)
            self.assertEqual(report['pending_count'], 40)
            self.assertFalse(report['ready'])
            self.assertIsNone(report['baseline'])
            self.assertIsNone(report['evidence'])

    def test_demo_covers_alignment_disambiguation_conflict_and_out_of_kb(self):
        from src.common import DEMO_MENTIONS_PATH, load_course_kb
        from src.mention_batch import align_csv

        _, rows = align_csv(DEMO_MENTIONS_PATH.read_text(encoding='utf-8-sig'), load_course_kb())
        decisions = {row['mention_id']: (row['status'], row['entity_id']) for row in rows}

        self.assertEqual(decisions, {
            'D01': ('ALIGNED', 'org-0001'),
            'D02': ('ALIGNED', 'org-0001'),
            'D03': ('ALIGNED', 'org-0002'),
            'D04': ('ALIGNED', 'org-0003'),
            'D05': ('NEEDS_REVIEW', ''),
            'D06': ('UNMATCHED', ''),
            'D07': ('NEEDS_REVIEW', ''),
        })

    @unittest.skipUnless(find_spec('streamlit'), 'Streamlit is not installed')
    def test_streamlit_demo_matches_batch_command(self):
        from streamlit.testing.v1 import AppTest

        with TemporaryDirectory() as directory:
            output_path = Path(directory) / 'aligned.csv'
            run = self.run_cli(
                'align-batch', '--input', ROOT / 'demo' / 'mentions.csv', '--output', output_path,
                cwd=directory,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            with output_path.open(encoding='utf-8-sig', newline='') as stream:
                expected_rows = list(csv.DictReader(stream))

        app = AppTest.from_file(str(ROOT / 'app.py')).run(timeout=10)
        self.assertFalse(app.exception)
        self.assertTrue(app.get('file_uploader'))
        from src.mention_batch import render_records
        import io
        app.button[0].click().run(timeout=10)
        self.assertFalse(app.exception)
        _, fmt, rows = app.session_state['batch']
        self.assertEqual(list(csv.DictReader(io.StringIO(render_records(rows, fmt)))), expected_rows)
        self.assertEqual(app.dataframe[0].value['状态'].tolist(), ['已对齐'] * 4 + ['待复核', '未匹配', '待复核'])
        app.get('pills')[1].set_value('待复核').run()
        self.assertEqual(app.dataframe[0].value['编号'].tolist(), ['D05', 'D07'])
        app.get('pills')[1].set_value('按法人分组').run()
        self.assertEqual(app.dataframe[0].value['文档数'].tolist(), [2, 1, 1])
        self.assertEqual(len(app.session_state['batch'][2]), 7)
        self.assertTrue(app.get('download_button'))
        app.button[0].click().run()
        self.assertNotIn('batch', app.session_state)
        app.button[1].click().run()
        self.assertFalse(app.exception)
        self.assertEqual([r['entity_id'] for r in app.session_state['batch'][2]], ['org-0001'] * 2)
        self.assertTrue(app.get('download_button'))


@unittest.skipUnless(find_spec('streamlit'), 'Streamlit is not installed')
class GuidedPageTests(unittest.TestCase):
    def test_pair_results_and_course_readiness_are_separate(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=10)
        app.get("pills")[0].set_value("评测").run()
        self.assertFalse(app.exception)
        self.assertIn("40 条", " ".join(m.value for m in app.markdown))
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertIn("待核验 2 条", " ".join(m.value for m in app.markdown))
        self.assertTrue(any("没有同一主体正例" in item.value for item in app.info))


if __name__ == '__main__':
    unittest.main()
