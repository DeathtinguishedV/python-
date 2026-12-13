"""基于参考知识库识别金融实体提及并生成上下文特征。"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.common import KB_PATH, PROCESSED, RAW, latest_jsonl, normalize_text, read_jsonl, write_json

FEATURE_TERMS = {
    "industry": ["半导体", "电子元件", "证券", "设备", "晶圆", "封装测试", "芯片设计", "电路板"],
    "product": ["服务器", "变压器", "输配电", "封装", "晶圆制造", "PCB", "电源管理", "ADC", "MCU", "风电"],
    "relation": ["控股股东", "实际控制人", "母公司", "子公司", "供应商", "客户", "经销", "收购", "持股"],
    "role": ["发行人", "申请人", "保荐人", "审计机构", "关联方"],
}


def extract_mentions(text: str, kb: dict[str, Any]) -> list[dict[str, Any]]:
    norm = normalize_text(text)
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for entity in kb.get("entities", []):
        candidates = [entity.get("standard_name", ""), *entity.get("aliases", []),
                      *entity.get("historical_names", [])]
        code = entity.get("security_code") or ""
        candidates.extend([code, code.replace(".SZ", "").replace(".SH", "").replace(".BJ", "")])
        for alias in sorted({x for x in candidates if x}, key=len, reverse=True):
            alias_norm = normalize_text(alias)
            if len(alias_norm) < 2 or alias_norm not in norm:
                continue
            key = (entity.get("security_code", ""), alias_norm)
            if key in seen:
                continue
            seen.add(key)
            start = norm.find(alias_norm)
            raw_start = max(0, start - 70)
            # 归一化会去符号，定位精确原文较复杂；用标准化文本窗口，保留充分可读证据。
            context = text[max(0, start - 100): min(len(text), start + len(alias) + 100)]
            found.append({
                "mention": alias, "entity_id": entity.get("entity_id"),
                "security_code": code, "standard_name": entity.get("standard_name"),
                "match_type": "security_code" if alias == code else (
                    "historical_name" if alias in entity.get("historical_names", []) else
                    "standard_name" if alias == entity.get("standard_name", "") else "alias"
                ),
                "context": context,
            })
    return found


def extract_record(record: dict[str, Any], kb: dict[str, Any]) -> dict[str, Any]:
    content = record.get("clean_text") or record.get("content") or ""
    if not content and record.get("title"):
        content = record["title"]
    mentions = extract_mentions(content, kb)
    features = {name: [term for term in terms if term.lower() in content.lower()]
                for name, terms in FEATURE_TERMS.items()}
    out = dict(record)
    out["text_for_alignment"] = content
    out["mentions"] = mentions
    out["context_features"] = features
    out["is_noise"] = bool(record.get("is_noise", len(content.strip()) < 8))
    return out


def process(records: list[dict[str, Any]], kb: dict[str, Any]) -> list[dict[str, Any]]:
    from financial_text_pipeline import clean_text
    results, seen = [], set()
    for row in records:
        text = clean_text(row.get("content", "") + " " + row.get("title", "")) or row.get("clean_text", "")
        if not text.strip() or text in seen:
            continue
        seen.add(text)
        results.append(extract_record({**row, "clean_text": text}, kb))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="抽取文本中的公司实体及上下文特征")
    parser.add_argument("--input", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=PROCESSED / "entity_mentions.jsonl")
    parser.add_argument("--kb", type=Path, default=KB_PATH)
    args = parser.parse_args()
    source = args.input or latest_jsonl(RAW / "collection") or latest_jsonl(PROCESSED)
    if source is None:
        parser.error("未找到输入 JSONL，请先运行 main.py collect")
    kb = json.loads(args.kb.read_text(encoding="utf-8"))
    results = process(read_jsonl(source), kb)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in results), encoding="utf-8")
    print(f"处理 {len(results)} 条文本：{args.output}")


if __name__ == "__main__":
    main()
