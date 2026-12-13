import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class BatchEntryTests(unittest.TestCase):
    def run_file(self, src, dst):
        return subprocess.run([sys.executable, str(ROOT / 'main.py'), 'align-batch',
                               '--input', str(src), '--output', str(dst)], cwd=dst.parent,
                              capture_output=True, text=True)

    def test_json_template_preserves_extra_data_and_matches_csv(self):
        with TemporaryDirectory() as d:
            dst = Path(d) / 'out.json'
            run = self.run_file(ROOT / 'demo/template.json', dst)
            self.assertEqual(run.returncode, 0, run.stderr)
            data = json.loads(dst.read_bytes())
            self.assertEqual(data[0]['stock_code'], '002156')
            self.assertEqual(data[0]['entity_id'], 'org-0001')
            self.assertIsInstance(data[0]['evidence'], list)
            self.assertEqual(data[1]['status'], 'NEEDS_REVIEW')
            run = self.run_file(ROOT / 'demo/template.csv', dst)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(dst.read_bytes()), data)

    def test_errors_preserve_input_and_destination(self):
        with TemporaryDirectory() as d:
            src = Path(d) / 'input.json'
            dst = Path(d) / 'out.csv'
            src.write_text('[{}]')
            dst.write_text('existing')
            run = self.run_file(src, dst)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn('mention', run.stderr)
            self.assertEqual(dst.read_text(), 'existing')
            src.write_bytes((ROOT / 'demo/template.json').read_bytes())
            before = src.read_bytes()
            self.assertNotEqual(self.run_file(src, src).returncode, 0)
            self.assertEqual(src.read_bytes(), before)

    def test_rejects_writes_to_reference_data_and_annotations(self):
        import shutil
        with TemporaryDirectory() as d:
            project = Path(d) / 'project'
            project.mkdir()
            shutil.copy2(ROOT / 'main.py', project)
            shutil.copytree(ROOT / 'src', project / 'src')
            for subdir in ('data', 'benchmark', 'demo'):
                (project / subdir).mkdir()
            kb = project / 'data/course_reference_kb.json'
            shutil.copy2(ROOT / 'data/course_reference_kb.json', kb)
            for command, source, output in (
                ('evaluate-mentions', 'benchmark/mention_eval.csv', kb),
                ('align-batch', 'demo/template.json', project / 'benchmark/mention_eval.csv'),
                ('align-batch', 'demo/template.json', project / 'demo/template.json'),
            ):
                with self.subTest(output=output):
                    if not output.exists():
                        output.write_bytes(b'original')
                    original = output.read_bytes()
                    run = subprocess.run([sys.executable, str(project / 'main.py'), command,
                                          '--input', str(ROOT / source), '--output', str(output)],
                                         cwd=d, capture_output=True, text=True)
                    self.assertNotEqual(run.returncode, 0)
                    self.assertIn('覆盖', run.stderr)
                    self.assertEqual(output.read_bytes(), original)
