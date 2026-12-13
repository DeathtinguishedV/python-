"""将名单及公开采集结果整理为标准实体参考知识库。"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.common import KB_PATH, RAW, latest_jsonl, unique
from src.mention_batch import write_atomic_text


def _workbook_entities(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    import openpyxl

    with closing(openpyxl.load_workbook(path, read_only=True, data_only=True)) as book:
        return _parse_sheets(book)


def _parse_sheets(book: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entities: dict[str, dict[str, Any]] = {}
    relations: list[dict[str, Any]] = []
    for row in book["建议目标"].iter_rows(values_only=True):
        vals = [str(v).strip() if v is not None else "" for v in row]
        if vals and vals[0] == "目标简称":
            continue
        if len(vals) >= 6 and re.fullmatch(r"\d{6}\.(?:SZ|SH|BJ)", vals[1]):
            code = vals[1]
            if code in entities and entities[code]["standard_name"] != vals[2]:
                raise ValueError(f"工作簿中 {code} 的企业名称冲突")
            entities[code] = {
                "entity_id": None,  # 名单未提供统一社会信用代码，待权威来源补录
                "standard_name": vals[2],
                "security_code": code,
                "aliases": [vals[0]],
                "historical_names": [],
                "industry": vals[3],
                "business_segment": vals[4],
                "registered_region": None,
                "executives": [],
                "subsidiaries": [],
                "source": "用户提供的企业实体对齐名单",
                "source_status": "名单字段，工商字段待权威核验",
            }
    for row in book["精选配对"].iter_rows(values_only=True):
        vals = [str(v).strip() if v is not None else "" for v in row]
        if (not vals or len(vals) < 11 or not re.fullmatch(r"P\d{2}", vals[0])
                or not re.fullmatch(r"\d{6}\.(?:SZ|SH|BJ)", vals[3])):
            continue
        target_code, distractor_code = vals[3], vals[5]
        relation = {
            "pair_id": vals[0], "target_code": target_code, "target_name": vals[4],
            "distractor_code": distractor_code, "distractor_name": vals[6],
            "confusion_type": vals[7], "relationship_note": vals[8],
            "disambiguation_clue": vals[9], "alias_clue": vals[10],
        }
        relations.append(relation)
        if re.fullmatch(r"\d{6}\.(?:SZ|SH|BJ)", target_code):
            target = entities.get(target_code)
            if target and vals[10]:
                # 工作簿中的箭头字段用于提示同一主体的历史名称/简称，保留为待核验别名。
                clue = re.sub(r"[（(][^）)]*(?:同一代码|同一主体|简称|曾用名)[^）)]*[）)]", "", vals[10])
                separator = r"\s*(?:→|->|=>)\s*"
                aliases = re.split(separator, clue)
                if "↔" in clue:
                    aliases = re.split(r"\s*↔\s*", clue)
                # 单向箭头的右侧通常是名单中的现名，只将左侧历史名作为新增别名。
                if re.search(separator, clue) and "↔" not in clue:
                    aliases = aliases[:1]
                for alias in aliases:
                    alias = alias.strip(" “”\"。，；")
                    if alias and alias != target["standard_name"]:
                        target["aliases"].append(alias)
        for code, name in ((target_code, vals[4]), (distractor_code, vals[6])):
            if not re.fullmatch(r"\d{6}\.(?:SZ|SH|BJ)", code):
                continue
            if code in entities and entities[code]["standard_name"] != name:
                raise ValueError(f"工作簿中 {code} 的企业名称冲突")
            entities.setdefault(code, {
                "entity_id": None, "standard_name": name, "security_code": code,
                "aliases": [], "historical_names": [], "industry": vals[1],
                "business_segment": vals[1], "registered_region": None,
                "executives": [], "subsidiaries": [],
                "source": "用户提供的精选配对表",
                "source_status": "待权威核验",
            })
        if vals[2]:
            entities[target_code]["aliases"].append(vals[2])
    return list(entities.values()), relations


def build_reference_kb(workbook: Path, raw_records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows, pairs = _workbook_entities(workbook)
    if not rows:
        raise ValueError("工作簿没有可用的企业记录")
    if KB_PATH.exists():
        kb = json.loads(KB_PATH.read_text(encoding="utf-8-sig"))
    else:
        kb = {
            "schema_version": "1.0",
            "primary_key": "entity_id",
            "primary_key_note": "统一社会信用代码。名单未提供的标识留空，待补录核验。",
            "entities": [], "relations": [],
            "sources": ["用户提供的企业名单工作簿", "项目采集的公开公告及新闻检索记录"],
        }

    # Start with the curated records, including non-listed entities and manual additions.
    by_code = {}
    for row in kb["entities"]:
        if code := row.get("security_code"):
            if code in by_code:
                raise ValueError(f"参考库中 {code} 重复")
            by_code[code] = row
    for row in rows:
        code = row["security_code"]
        if code not in by_code:
            kb["entities"].append(row)
            by_code[code] = row
        current = by_code[code]
        if current.get("standard_name") != row.get("standard_name"):
            raise ValueError(f"{code} 名称与现有主体冲突，请核验后再重建")
        current["aliases"] = unique([*current.get("aliases", []), *row["aliases"]])

    for record in raw_records or []:
        code = str(record.get("entity_code") or "").upper()
        matches = [e for key, e in by_code.items() if code in (key, key.split(".")[0])]
        if len(matches) != 1:
            continue
        entity = matches[0]
        alias = re.sub(r"<[^>]+>", "", record.get("entity_name") or "").strip()
        if alias and alias not in entity["aliases"]:
            entity["aliases"].append(alias)
        if not entity.get("registered_region") and record.get("registered_region"):
            entity["registered_region"] = record["registered_region"]

    relationships = {pair["pair_id"]: pair for pair in kb.get("relations", [])}
    for pair in pairs:
        relationships.setdefault(pair["pair_id"], pair)
    kb["relations"] = list(relationships.values())
    if kb.get("schema_version") == "2.0" or "entity_id_verification" in kb:
        # Validate before replacing a curated file, keeping its existing storage format.
        from src.knowledge import upgrade_kb
        validated = upgrade_kb(kb)
        if kb.get("schema_version") == "2.0":
            kb = validated
    write_atomic_text(KB_PATH, json.dumps(kb, ensure_ascii=False, indent=2))
    return kb


def collect(workbook: Path, days: int = 365, per_entity: int = 30) -> Path:
    """调用已有公开信息采集脚本，并将下载结果存档到 data/raw。"""
    from financial_text_pipeline import main as pipeline_main
    from unittest.mock import patch

    output = RAW / "collection"
    output.mkdir(parents=True, exist_ok=True)
    argv = ["financial_text_pipeline.py", "--input", str(workbook), "--days", str(days),
            "--per-entity", str(per_entity), "--output-dir", str(output)]
    with patch.object(sys, "argv", argv):
        pipeline_main()
    latest = latest_jsonl(output)
    if latest is None:
        raise RuntimeError("采集流程未生成 JSONL 结果")
    return latest


def main() -> None:
    parser = argparse.ArgumentParser(description="采集公开金融文本并构建参考知识库")
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--per-entity", type=int, default=30)
    parser.add_argument("--skip-collection", action="store_true")
    args = parser.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    local_copy = RAW / args.workbook.name
    if args.workbook.resolve() != local_copy.resolve():
        shutil.copy2(args.workbook, local_copy)
    records_path = latest_jsonl(RAW / "collection")
    if not args.skip_collection:
        records_path = collect(args.workbook, args.days, args.per_entity)
    records = []
    if records_path:
        from src.common import read_jsonl
        records = read_jsonl(records_path)
    kb = build_reference_kb(local_copy, records)
    print(f"知识库实体：{len(kb['entities'])}；配对关系：{len(kb['relations'])}")
    print(f"知识库文件：{KB_PATH}")


if __name__ == "__main__":
    main()
