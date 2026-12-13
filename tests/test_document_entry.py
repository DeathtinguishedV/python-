import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class DocumentEntryTests(unittest.TestCase):
    def test_trace_to_two_source_documents(self):
        docs = [{"url": "doc1", "content": "通富微电发布公告。"},
                {"source_doc": "doc2", "content": "通富微电子股份有限公司披露半年报。"}]
        with TemporaryDirectory() as d:
            src, dst = Path(d, "docs.jsonl"), Path(d, "result.json")
            src.write_text("\n".join(json.dumps(doc) for doc in docs), encoding="utf-8")
            args = [sys.executable, str(ROOT / "main.py"), "align-documents", "--input", src, "--output", dst]
            run = subprocess.run(args, cwd=d, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            rows = json.loads(dst.read_bytes())
            self.assertEqual([r["source_doc"] for r in rows], ["doc1", "doc2"])
            for r in rows:
                raw = docs[r["source_row"] - 1][r["source_field"]]
                self.assertEqual(r["mention"], raw[r["start"]:r["end"]])
                self.assertEqual(r["entity_id"], "org-0001")
            before = dst.read_bytes()
            src.write_text('{"content":"不存在的名称"}', encoding="utf-8")
            self.assertNotEqual(subprocess.run(args, cwd=d, capture_output=True).returncode, 0)
            self.assertEqual(dst.read_bytes(), before)

    def test_batch_snapshot_switch_does_not_change_course_default(self):
        with TemporaryDirectory() as d:
            dst = Path(d, "aligned.json")
            for snapshot, status in [("course", "UNMATCHED"), ("full", "ALIGNED")]:
                run = subprocess.run([sys.executable, str(ROOT / "main.py"), "align-batch",
                                      "--input", ROOT / "demo/mentions.csv", "--output", dst,
                                      "--snapshot", snapshot], cwd=d, capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(json.loads(dst.read_bytes())[5]["status"], status)
