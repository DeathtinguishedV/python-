"""Chinese labels and views shared by the guided demonstration and detail page."""
from __future__ import annotations

from collections import defaultdict

STATUS = {"ALIGNED": "已对齐", "NEEDS_REVIEW": "待复核", "UNMATCHED": "未匹配"}
FIELDS = {
    "mention_id": "记录编号", "source_doc": "来源文档", "mention": "企业名称",
    "context": "原文上下文", "stock_code": "证券代码", "credit_code": "统一社会信用代码",
    "region": "地区",
}
SIGNALS = {
    "name": "名称", "stock_code": "证券代码", "credit_code": "信用代码",
    "region": "地区", "business": "业务", "context_full_name": "上下文全称",
    "unknown_identifier": "无法核实的代码",
}


def reason(row):
    evidence = row["evidence"]
    if row["status"] == "UNMATCHED":
        return "当前参考库中没有足够匹配的企业。请检查名称或扩大参考范围。"
    for item in evidence:
        if item["kind"] in ("conflict", "decision"):
            return item["value"]
    for kind in ("stock_code", "credit_code", "context_full_name", "region", "business"):
        hits = [e["value"] for e in evidence if e["kind"] == kind and e["entity_id"] == row["entity_id"]]
        if hits:
            value = max(hits, key=len)
            return f"{SIGNALS[kind]}“{value}”与这家企业的资料一致。"
    return "名称与参考库中唯一的全称、别名或曾用名一致。"


def result_view(rows):
    return [
        {"编号": r["mention_id"], "原始名称": r["mention"], "标准法人名称": r["canonical_name"] or "—",
         "状态": STATUS[r["status"]], "判断依据": reason(r)}
        for r in rows
    ]


def group_view(rows):
    """Only confirmed links can share a group. Never collapse blank IDs together."""
    groups = defaultdict(list)
    for row in rows:
        if row["status"] == "ALIGNED":
            groups[row["entity_id"]].append(row)
    return [
        {"法人 ID": key, "标准法人名称": items[0]["canonical_name"], "提及次数": len(items),
         "文档数": len({r["source_doc"] for r in items}),
         "原始名称": "、".join(dict.fromkeys(r["mention"] for r in items)),
         "记录编号": "、".join(r["mention_id"] for r in items)}
        for key, items in groups.items()
    ]
