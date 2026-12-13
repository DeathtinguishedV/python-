"""将名单及公开采集结果整理为标准实体参考知识库。"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.common import DATA, KB_PATH, RAW, latest_jsonl, write_json


def _workbook_entities(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    import openpyxl

    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    entities: dict[str, dict[str, Any]] = {}
    relations: list[dict[str, Any]] = []
    for row in book["建议目标"].iter_rows(values_only=True):
        vals = [str(v).strip() if v is not None else "" for v in row]
        if vals and vals[0] == "目标简称":
            continue
        if len(vals) >= 6 and re.fullmatch(r"\d{6}\.(?:SZ|SH|BJ)", vals[1]):
            code = vals[1]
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
            entities.setdefault(code, {
                "entity_id": None, "standard_name": name, "security_code": code,
                "aliases": [], "historical_names": [], "industry": vals[1],
                "business_segment": vals[1], "registered_region": None,
                "executives": [], "subsidiaries": [],
                "source": "用户提供的精选配对表",
                "source_status": "待权威核验",
            })
        if target_code in entities and vals[2]:
            entities[target_code]["aliases"].append(vals[2])
    book.close()
    return list(entities.values()), relations


def build_reference_kb(workbook: Path, raw_records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    entities, relations = _workbook_entities(workbook)
    # 重采文本时保留已核验的信用代码、来源及补录的非上市主体。
    existing = json.loads(KB_PATH.read_text(encoding="utf-8")) if KB_PATH.exists() else {}
    old_by_code = {e["security_code"]: e for e in existing.get("entities", []) if e.get("security_code")}
    for entity in entities:
        old = old_by_code.get(entity["security_code"], {})
        for key, value in old.items():
            if key == "entity_id" or key.startswith("entity_id_"):
                entity[key] = value
        entity["aliases"] = list(dict.fromkeys(entity["aliases"] + old.get("aliases", [])))
        entity["historical_names"] = old.get("historical_names", [])
    entities.extend(e for e in existing.get("entities", []) if not e.get("security_code"))
    if raw_records:
        for row in raw_records:
            code = str(row.get("entity_code") or "").split(".")[0]
            entity = next((e for e in entities if (e.get("security_code") or "").startswith(code + ".")), None)
            if not entity:
                continue
            entity["aliases"] = list(dict.fromkeys(entity["aliases"] + [row.get("entity_name", "")]))
            title = row.get("title", "")
            content = row.get("content", "")
            for label, field in (("registered_region", "registered_region"),):
                if entity[field] is None and label in row:
                    entity[field] = row[label]
    # 简称来自名单，披露标题中的 HTML 标记已由采集器留下原始证据，此处仅清理标签。
    for entity in entities:
        entity["aliases"] = list(dict.fromkeys(
            re.sub(r"<[^>]+>", "", alias).strip()
            for alias in entity["aliases"] if alias and alias.strip()
        ))
    kb = {
        "schema_version": "1.0",
        "primary_key": "entity_id",
        "primary_key_note": existing.get("primary_key_note", "境内主体使用已核验统一社会信用代码；境外主体保留证券代码作为带辖区的本地标识。"),
        "entities": entities,
        "relations": relations,
        "sources": ["用户提供的企业名单工作簿", "项目采集的公开公告及新闻检索记录"],
    }
    write_json(KB_PATH, kb)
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
