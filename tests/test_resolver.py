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
                result = resolve_mention(name, "", KB, use_evidence=False)
                self.assertEqual(result["status"], "ALIGNED")
                self.assertEqual(result["entity_id"], "company-tf")

    def test_shared_alias_keeps_both_candidates_without_evidence(self):
        for context, use_evidence in (("", True), ("证券代码300408.SZ", False)):
            with self.subTest(context=context, use_evidence=use_evidence):
                result = resolve_mention("三环集团", context, KB, use_evidence=use_evidence)
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                self.assertEqual(result["entity_id"], "")
                self.assertEqual(result["canonical_name"], "")
                self.assertEqual(
                    [candidate["entity_id"] for candidate in result["candidates"]],
                    ["company-cha", "company-wuh"],
                )

    def test_shared_alias_links_to_different_entities_with_distinct_evidence(self):
        for context, expected_id in (
            ("证券代码：３００４０８。", "company-cha"),
            ("证券代码为300408。", "company-cha"),
            ("股票代码 300408.SZ。", "company-cha"),
            ("三环集团在武汉生产汽车零部件，从事制造。", "company-wuh"),
            ("统一社会信用代码：914200001775644500。", "company-wuh"),
            ("潮州三环（集团）股份有限公司发布公告。", "company-cha"),
        ):
            with self.subTest(context=context):
                result = resolve_mention("三环集团", context, KB)
                self.assertEqual(result["status"], "ALIGNED")
                self.assertEqual(result["entity_id"], expected_id)
                self.assertEqual(result["candidates"][0]["entity_id"], expected_id)
                self.assertTrue(any(
                    item["entity_id"] == expected_id and item["field"] == "context"
                    for item in result["evidence"]
                ))

    def test_common_business_term_cannot_resolve_shared_alias(self):
        result = resolve_mention("三环集团", "从事制造。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")

    def test_structured_stock_and_credit_codes_can_supply_candidate(self):
        for codes, expected_id in (
            ({"stock_code": "002156"}, "company-tf"),
            ({"stock_code": "００２１５６．ｓｚ"}, "company-tf"),
            ({"credit_code": "914200001775644500"}, "company-wuh"),
        ):
            with self.subTest(codes=codes):
                result = resolve_mention("某主体", "", KB, **codes)
                self.assertEqual(result["status"], "ALIGNED")
                self.assertEqual(result["entity_id"], expected_id)

    def test_explicit_codes_in_mention_are_supported_in_evidence_mode(self):
        result = resolve_mention("002156", "", KB)
        self.assertEqual(result["entity_id"], "company-tf")
        self.assertEqual(resolve_mention("002156", "", KB, use_evidence=False)["status"], "UNMATCHED")

    def test_conflicting_subject_evidence_requires_review(self):
        for mention, context, fields in (
            ("三环集团", "", {"stock_code": "300408.SZ", "credit_code": "914200001775644500"}),
            ("通富微电子股份有限公司", "", {"stock_code": "300408.SZ"}),
            ("通富微电", "股票代码：300408.SZ。", {}),
            ("三环集团", "证券代码 300408；统一社会信用代码 914200001775644500。", {}),
            ("三环集团", "证券代码 300408；公司在武汉。", {}),
            ("三环集团", "公司在潮州。", {"region": "武汉"}),
        ):
            with self.subTest(mention=mention, context=context, fields=fields):
                result = resolve_mention(mention, context, KB, **fields)
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                self.assertEqual(result["entity_id"], "")
                self.assertTrue(any(item["kind"] == "conflict" for item in result["evidence"]))

    def test_structured_wrong_exchange_does_not_fall_back_to_bare_code(self):
        result = resolve_mention("某主体", "", KB, stock_code="300408.SH")
        self.assertEqual(result["status"], "UNMATCHED")
        self.assertEqual(result["candidates"], [])

    def test_explicit_unknown_context_code_does_not_silently_yield_to_alias(self):
        result = resolve_mention("通富微电", "证券代码：002156.SH。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertTrue(any(
            item["kind"] == "unknown_identifier" and item["value"] == "002156.SH"
            for item in result["evidence"]
        ))

    def test_latin_name_is_not_treated_as_a_credit_code(self):
        kb = {"entities": [{"entity_id": "company-en", "standard_name": "ABCDEFGHIJKLMNOPQR"}]}
        result = resolve_mention("ABCDEFGHIJKLMNOPQR", "", kb)
        self.assertEqual(result["status"], "ALIGNED")

    def test_close_fuzzy_candidates_remain_undecided(self):
        kb = {"entities": [
            {"entity_id": "company-a", "standard_name": "广东设备发展有限公司"},
            {"entity_id": "company-b", "standard_name": "广东设备咨询有限公司"},
        ]}
        result = resolve_mention("广东设备服务有限公司", "", kb)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual({item["entity_id"] for item in result["candidates"]}, {"company-a", "company-b"})

    def test_fuzzy_only_branch_name_requires_review_in_evidence_mode(self):
        mention = "通富微电子股份有限公司北京分公司"
        result = resolve_mention(mention, "", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")
        self.assertEqual(result["candidates"][0]["entity_id"], "company-tf")
        baseline = resolve_mention(mention, "", KB, use_evidence=False)
        self.assertEqual(baseline["entity_id"], "company-tf")

    def test_weak_context_cannot_canonicalize_fuzzy_name(self):
        mention = "通富微电子股份有限公司北京分公司"
        for context in ("位于南通", "主营封装测试", "南通封装测试"):
            with self.subTest(context=context):
                result = resolve_mention(mention, context, KB)
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                self.assertEqual(result["entity_id"], "")
                self.assertEqual(result["candidates"][0]["entity_id"], "company-tf")

    def test_labeled_unknown_credit_code_conflicts_with_known_alias(self):
        credit_code = "91310115754792112E"
        for separator in ("：", "为"):
            with self.subTest(separator=separator):
                result = resolve_mention("通富微电", f"统一社会信用代码{separator}{credit_code}。", KB)
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                self.assertTrue(any(
                    item["kind"] == "unknown_identifier" and item["value"] == credit_code
                    for item in result["evidence"]
                ))
        result = resolve_mention("通富微电", f"历史记录编号：{credit_code}。", KB)
        self.assertEqual(result["entity_id"], "company-tf")

    def test_unlabeled_qualified_ticker_with_wrong_exchange_conflicts(self):
        result = resolve_mention("通富微电", "公告头部 002156.SH。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertTrue(any(
            item["kind"] == "unknown_identifier" and item["value"] == "002156.SH"
            for item in result["evidence"]
        ))
        result = resolve_mention("通富微电", "参考证券 167777.SH。", KB)
        self.assertEqual(result["entity_id"], "company-tf")

    def test_context_codes_require_boundaries_and_exchange(self):
        for context in (
            "收据编号 93004087。",
            "收据编号 300408。",
            "证券代码：93004087。",
            "证券代码：300408.SH。",
            "证券代码：300408.SZX。",
            "凭证编号 A300408.SZ3。",
        ):
            with self.subTest(context=context):
                result = resolve_mention("三环集团", context, KB)
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                self.assertFalse(any(item["kind"] == "stock_code" for item in result["evidence"]))

    def test_raw_document_code_cannot_recall_an_unrelated_mention(self):
        result = resolve_mention("青海雪原餐饮服务有限公司", "关联方的证券代码：300408.SZ。", KB)
        self.assertEqual(result["status"], "UNMATCHED")
        self.assertEqual(result["entity_id"], "")

    def test_counterparty_context_code_is_not_subject_evidence(self):
        result = resolve_mention("三环集团", "供应商证券代码为300408。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")

    def test_repeated_branch_name_is_not_independent_evidence(self):
        mention = "通富微电子股份有限公司北京分公司"
        result = resolve_mention(mention, f"{mention}发布公告。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")

    def test_region_substring_in_place_name_is_not_locality_evidence(self):
        result = resolve_mention("三环集团", "活动地点：潮州公园。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")

    def test_locality_cue_still_resolves_shared_alias(self):
        result = resolve_mention("三环集团", "公司在潮州。", KB)
        self.assertEqual(result["status"], "ALIGNED")
        self.assertEqual(result["entity_id"], "company-cha")

    def test_discloser_code_is_not_subject_evidence(self):
        result = resolve_mention("三环集团", "披露方证券代码：300408。三环集团是交易标的。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")

    def test_counterparty_name_is_not_subject_evidence(self):
        result = resolve_mention("三环集团", "三环集团向供应商潮州三环（集团）股份有限公司采购原料。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")

    def test_counterparty_business_term_is_not_subject_evidence(self):
        result = resolve_mention("三环集团", "客户从事汽车零部件生产。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")

    def test_street_name_is_not_locality_evidence(self):
        result = resolve_mention("三环集团", "注册地址：武汉路88号。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")

    def test_negated_location_is_not_locality_evidence(self):
        result = resolve_mention("三环集团", "注册地不在武汉。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")

    def test_venue_name_is_not_locality_evidence(self):
        result = resolve_mention("三环集团", "三环集团在潮州大学举行发布会。", KB)
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["entity_id"], "")
