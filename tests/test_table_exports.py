"""Streamlit's built-in CSV toolbar exports the values sent to st.dataframe."""

import json
import unittest
from importlib.util import find_spec
from pathlib import Path


@unittest.skipUnless(find_spec("streamlit"), "Streamlit is not installed")
class TableExportTests(unittest.TestCase):
    def test_preview_results_and_groups_escape_cells_without_modifying_json(self):
        from streamlit.testing.v1 import AppTest
        from src.mention_batch import render_records

        row = {"mention_id": "=1+2", "source_doc": " @source", "mention": "通富微电"}
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run(timeout=10)
        upload = app.get("file_uploader")[0]
        if not hasattr(upload, "upload"):
            self.skipTest("This Streamlit version does not support file upload in AppTest")
        upload.upload("example.json", json.dumps([row]).encode(), "application/json").run()
        self.assertEqual(app.dataframe[0].value["记录编号"].tolist(), ["'=1+2"])
        self.assertEqual(app.dataframe[0].value["来源文档"].tolist(), ["' @source"])
        next(b for b in app.button if b.label == "开始对齐").click().run()
        self.assertEqual(app.dataframe[0].value["编号"].tolist(), ["'=1+2"])
        app.get("pills")[1].set_value("按法人分组").run()
        self.assertEqual(app.dataframe[0].value["记录编号"].tolist(), ["'=1+2"])
        _, fmt, rows = app.session_state["batch"]
        saved = json.loads(render_records(rows, fmt, spreadsheet_safe=True))[0]
        self.assertEqual({k: saved[k] for k in row}, row)
