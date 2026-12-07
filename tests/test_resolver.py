from unittest import TestCase

from src.resolver import resolve_mention


KB = {
    "entities": [
        {
            "entity_id": "company-cha",
            "standard_name": "潮州三环（集团）股份有限公司",
            "aliases": ["三环集团"],
            "security_code": "300408.SZ",
            "unified_social_credit_code": "91445100282274017L",
            "evidence_terms": {"region": ["潮州"], "business": ["陶瓷元件", "制造"]},
        },
        {
            "entity_id": "company-wuh",
            "standard_name": "三环集团有限公司",
            "aliases": ["三环集团"],
            "security_code": None,
            "unified_social_credit_code": "914200001775644500",
            "evidence_terms": {"region": ["武汉"], "business": ["汽车零部件", "制造"]},
        },
        {
            "entity_id": "company-tf",
            "standard_name": "通富微电子股份有限公司",
            "aliases": ["通富微电"],
            "historical_names": ["南通富士通微电子股份有限公司"],
            "security_code": "002156.SZ",
            "unified_social_credit_code": "91320000608319749X",
            "evidence_terms": {"region": ["南通"], "business": ["封装测试"]},
        },
    ]
}


class ResolveMentionTest(TestCase):
    def test_full_name_alias_and_historical_name_share_id(self):
        for name in ("通富微电子股份有限公司", "通富微电", "南通富士通微电子股份有限公司"):
            with self.subTest(name=name):
                result = resolve_mention(name, KB, use_evidence=False)
                self.assertEqual(result["status"], "ALIGNED")
                self.assertEqual(result["entity_id"], "company-tf")

    def test_shared_alias_keeps_both_candidates_without_evidence(self):
        for use_evidence in (True, False):
            with self.subTest(use_evidence=use_evidence):
                result = resolve_mention("三环集团", KB, use_evidence=use_evidence)
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                self.assertEqual(result["entity_id"], "")
                self.assertEqual(result["canonical_name"], "")
                self.assertEqual(
                    [candidate["entity_id"] for candidate in result["candidates"]],
                    ["company-cha", "company-wuh"],
                )

    def test_structured_stock_and_credit_codes_can_supply_candidate(self):
        for codes, expected_id in (
            ({"stock_code": "002156"}, "company-tf"),
            ({"stock_code": "００２１５６．ｓｚ"}, "company-tf"),
            ({"credit_code": "914200001775644500"}, "company-wuh"),
        ):
            with self.subTest(codes=codes):
                result = resolve_mention("某主体", KB, **codes)
                self.assertEqual(result["status"], "ALIGNED")
                self.assertEqual(result["entity_id"], expected_id)

    def test_explicit_codes_in_mention_are_supported_in_evidence_mode(self):
        result = resolve_mention("002156", KB)
        self.assertEqual(result["entity_id"], "company-tf")
        self.assertEqual(resolve_mention("002156", KB, use_evidence=False)["status"], "UNMATCHED")

    def test_conflicting_subject_evidence_requires_review(self):
        for mention, fields in (
            ("三环集团", {"stock_code": "300408.SZ", "credit_code": "914200001775644500"}),
            ("通富微电子股份有限公司", {"stock_code": "300408.SZ"}),
        ):
            with self.subTest(mention=mention, fields=fields):
                result = resolve_mention(mention, KB, **fields)
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                self.assertEqual(result["entity_id"], "")
                self.assertTrue(any(item["kind"] == "conflict" for item in result["evidence"]))

    def test_structured_wrong_exchange_does_not_fall_back_to_bare_code(self):
        result = resolve_mention("某主体", KB, stock_code="300408.SH")
        self.assertEqual(result["status"], "UNMATCHED")
        self.assertEqual(result["candidates"], [])

    def test_latin_name_is_not_treated_as_a_credit_code(self):
        kb = {"entities": [{"entity_id": "company-en", "standard_name": "ABCDEFGHIJKLMNOPQR"}]}
        result = resolve_mention("ABCDEFGHIJKLMNOPQR", kb)
        self.assertEqual(result["status"], "ALIGNED")

    def test_close_fuzzy_candidates_remain_undecided(self):
        kb = {"entities": [
            {"entity_id": "company-a", "standard_name": "广东设备发展有限公司"},
            {"entity_id": "company-b", "standard_name": "广东设备咨询有限公司"},
        ]}
        result = resolve_mention("广东设备服务有限公司", kb)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual({item["entity_id"] for item in result["candidates"]}, {"company-a", "company-b"})

    def test_fuzzy_only_branch_name_requires_review_in_evidence_mode(self):
        mention = "通富微电子股份有限公司北京分公司"
        result = resolve_mention(mention, KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")
        self.assertEqual(result["candidates"][0]["entity_id"], "company-tf")
        baseline = resolve_mention(mention, KB, use_evidence=False)
        self.assertEqual(baseline["entity_id"], "company-tf")
