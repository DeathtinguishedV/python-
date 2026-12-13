"""检查核验数据边界、身份标识、歧义保留及采集重建保护。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.aligner_improved import align
from src.common import BENCHMARK_PATH, KB_PATH, spreadsheet_safe_value
from src.data_collector import build_reference_kb
from src.evaluator import evaluate, metrics


class ProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kb = json.loads(KB_PATH.read_text(encoding="utf-8"))
        cls.samples = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))

    def test_imported_annotations_preserved(self):
        self.assertEqual(len(self.samples), 116)
        self.assertEqual(sum(x["gold_same"] is False for x in self.samples), 113)
        self.assertEqual({x["sample_id"] for x in self.samples if x["gold_same"] is None},
                         {"P20-2", "P20-3", "P20-4"})

    def test_negative_only_metrics(self):
        result = metrics([False, False], [True, False])
        self.assertEqual(result["false_merge_rate"], 0.5)
        self.assertIsNone(result["recall"])
        self.assertIsNone(result["f1"])

    def test_mixed_labels_metrics(self):
        result = metrics([True, True, False, False], [True, False, True, False])
        self.assertEqual(result["precision"], 0.5)
        self.assertEqual(result["recall"], 0.5)
        self.assertEqual(result["f1"], 0.5)

    def test_strings_are_not_boolean_labels(self):
        with self.assertRaises(ValueError):
            evaluate([{"sample_id": "bad", "gold_same": "false"}], self.kb)

    def test_identity_inputs_and_noisy_nil(self):
        e = self.kb["entities"][0]
        for mention in [e["standard_name"], e["security_code"], e["entity_id"], e["aliases"][0]]:
            self.assertEqual(align(mention, "", self.kb)["decision"], e["entity_id"])
        self.assertEqual(align("绝无此企业名称XYZ", "", self.kb)["decision"], "NIL")

    def test_shared_short_name_abstains(self):
        result = align("三环集团", "", self.kb)
        self.assertEqual(result["decision"], "NIL")
        self.assertEqual(result["status"], "needs_review")

    def test_pending_rows_not_scored(self):
        report = evaluate(self.samples, self.kb)
        self.assertEqual(report["sample_count"], 116)
        self.assertEqual(report["unique_sample_count"], 87)
        self.assertEqual(report["duplicate_count"], 29)
        self.assertEqual(report["labeled_count"], 85)
        self.assertEqual(report["pending_count"], 2)
        self.assertEqual(len(report["predictions"]), 85)
        self.assertIsNone(report["improved"]["recall"])

    def test_duplicate_inputs_with_conflicting_labels_are_rejected(self):
        rows = [
            {"sample_id": "a", "mention_a": "甲公司", "mention_b": "乙公司",
             "context": "相同文本。", "gold_same": False},
            {"sample_id": "b", "mention_a": "乙公司", "mention_b": "甲公司",
             "context": "相同文本。", "gold_same": True},
        ]
        with self.assertRaisesRegex(ValueError, "人工标签冲突"):
            evaluate(rows, self.kb)

    def test_exact_name_with_conflicting_context_code_requires_review(self):
        company = next(e for e in self.kb["entities"] if e["security_code"] == "002156.SZ")
        result = align(company["aliases"][0], "证券代码为002371.SZ。", self.kb)
        self.assertEqual(result["decision"], "NIL")
        self.assertEqual(result["status"], "needs_review")

    def test_counterparty_identity_does_not_disambiguate_subject(self):
        result = align("三环集团", "供应商证券代码为300408.SZ。", self.kb)
        self.assertEqual(result["decision"], "NIL")
        self.assertEqual(result["status"], "needs_review")

    def test_counterparty_full_name_is_not_independent_subject_evidence(self):
        result = align(
            "三环集团",
            "三环集团向供应商潮州三环（集团）股份有限公司采购原料。",
            self.kb,
        )
        self.assertEqual(result["decision"], "NIL")
        self.assertEqual(result["status"], "needs_review")

    def test_unambiguous_full_name_in_context_resolves_shared_alias(self):
        result = align("三环集团", "潮州三环（集团）股份有限公司发布公告。", self.kb)
        self.assertEqual(result["decision"], "91445100282274017L")
        self.assertEqual(result["status"], "aligned")

    def test_context_locality_requires_a_locality_cue(self):
        kb = {"entities": [
            {"entity_id": "a", "standard_name": "甲地公司", "aliases": ["同名企业"],
             "registered_region": "武汉"},
            {"entity_id": "b", "standard_name": "乙地公司", "aliases": ["同名企业"],
             "registered_region": "潮州"},
        ]}
        for context in ("活动地点：武汉路88号。", "公司注册地不在武汉。"):
            with self.subTest(context=context):
                self.assertEqual(align("同名企业", context, kb)["decision"], "NIL")
        self.assertEqual(align("同名企业", "公司在武汉。", kb)["decision"], "a")

    def test_fuzzy_name_alone_does_not_auto_link(self):
        result = align("通富微电子股份有限公司北京分公司", "", self.kb)
        self.assertEqual(result["decision"], "NIL")
        self.assertEqual(result["status"], "needs_review")

    def test_spreadsheet_formula_cells_are_escaped(self):
        for value in ("=1+1", " +1+1", "-1+1", "@SUM(A1:A2)", "\t=1+1"):
            with self.subTest(value=value):
                self.assertEqual(spreadsheet_safe_value(value), "'" + value)
        self.assertEqual(spreadsheet_safe_value("普通公司名称"), "普通公司名称")

    def test_rebuild_preserves_verified_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "reference_kb.json"
            destination.write_text(json.dumps(self.kb, ensure_ascii=False), encoding="utf-8")
            workbook = KB_PATH.parent / "raw" / "企业实体对齐名单筛选.xlsx"
            with patch("src.data_collector.KB_PATH", destination):
                rebuilt = build_reference_kb(workbook)
            original = {e["standard_name"]: e for e in self.kb["entities"]}
            self.assertEqual(len(rebuilt["entities"]), len(original))
            for entity in rebuilt["entities"]:
                old = original[entity["standard_name"]]
                self.assertEqual(entity["entity_id"], old["entity_id"])
                self.assertEqual(entity["entity_id_source_url"], old["entity_id_source_url"])

    def test_last_announcement_page_returns_requested_limit(self):
        from financial_text_pipeline import fetch_cninfo
        response = {"hasMore": False, "announcements": [
            {"announcementTitle": f"公告{i}", "adjunctUrl": f"test{i}.pdf"} for i in range(5)]}
        with patch("financial_text_pipeline.http_json", return_value=response), patch(
                "financial_text_pipeline.fetch_pdf_text", return_value=("正文", "pdf_text")):
            rows = fetch_cninfo("002156", "id", "公司", "2026-01-01", "2026-12-06", 3)
        self.assertEqual(len(rows), 3)

    def test_cleaning_preserves_raw_content_and_deduplicates(self):
        from src.entity_extractor import process
        raw = "<b>通富微电子股份有限公司</b>\u200b"
        result = process([{"content": raw}, {"content": raw}, {"content": "", "url": "trace"}], self.kb)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["content"], raw)
        self.assertNotIn("<b>", result[0]["clean_text"])
        self.assertTrue(result[0]["mentions"])


if __name__ == "__main__":
    unittest.main()
