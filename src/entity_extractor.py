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
from financial_text_pipeline import clean_text
from src.common import PROCESSED, RAW, check_export_path, latest_jsonl
from src.mention_batch import read_json_line, write_atomic_text

FEATURE_TERMS = {
    "industry": ["半导体", "电子元件", "证券", "设备", "晶圆", "封装测试", "芯片设计", "电路板"],
    "product": ["服务器", "变压器", "输配电", "封装", "晶圆制造", "PCB", "电源管理", "ADC", "MCU", "风电"],
    "relation": ["控股股东", "实际控制人", "母公司", "子公司", "供应商", "客户", "经销", "收购", "持股"],
    "role": ["发行人", "申请人", "保荐人", "审计机构", "关联方"],
}


# 匹配串等长映射到原文，避免 NFKC 扩展字符和 HTML 标签造成坐标漂移。
_WIDTH = str.maketrans({chr(i): chr(i - 0xFEE0) for i in range(0xFF01, 0xFF5F)})
_TAGS = re.compile(r"</?[a-zA-Z][^>]*>|[\u200b-\u200f\ufeff\u3000]")
_CODE = re.compile(r"(?<![A-Za-z0-9_.])[0-9]{6}(?:\.[A-Za-z]{2})?(?![A-Za-z0-9_]|\.[A-Za-z0-9_])")
_CODE_LABEL = re.compile(r"(?:证券|證券|股票)(?:代码|代碼|代号|代號)\s*(?:为|為|是)?\s*:?\s*$")
# 抑制“中微半导”嵌在“上海中微半导体股份有限公司”一类更长、未知主体中的误报。
_COMPANY_SUFFIX = r"(?:股份有限公司|有限公司|股份公司|有限责任公司|分公司)"
# “投资上海某公司”常表示动作，“投资管理有限公司”及“投资（上海）有限公司”则是名称。
_INVESTMENT_NOUN = rf"(?:{_COMPANY_SUFFIX}|管理|发展|集团|控股|基金|咨询|合伙|实业|资本|运营|建设|服务|[(])"
_LONGER_COMPANY = re.compile(
    rf"(?:(?!与|和|向|为|及|、|供应商|客户|收购|签约|投资(?!{_INVESTMENT_NOUN}))[\u4e00-\u9fff()]){{0,12}}"
    + _COMPANY_SUFFIX
)


def _surface(text: str) -> str:
    return _TAGS.sub(lambda match: ' ' * len(match[0]), text.translate(_WIDTH))


def _context(text: str, start: int, end: int) -> str:
    # 相邻句子中的主体代码和地址不应参与本句的消歧。
    left, right = text[max(0, start - 100):start], text[end:end + 100]
    return re.split(r'[。！？]', left)[-1] + text[start:end] + re.split(r'[。！？]', right)[0]


def extract_mentions(text: str, kb: dict[str, Any]) -> list[dict[str, Any]]:
    """仅抽取库内名称及证券代码。start/end 为原字段从零计的左闭右开区间。"""
    names, codes = {}, {}
    for index, entity in enumerate(kb.get("entities", [])):
        for kind, values in (
            ("standard_name", [entity.get("standard_name")]),
            ("historical_name", entity.get("historical_names", [])),
            ("alias", entity.get("aliases", [])),
        ):
            for name in values:
                key = re.sub(r"\s+", "", _surface(name or "")).lower()
                if len(key) >= 2:
                    names.setdefault(key, {}).setdefault(index, (entity, kind))
        code = entity.get("security_code")
        if code:
            for value in (code.upper(), code.split(".")[0]):
                codes.setdefault(value, {})[index] = (entity, "security_code")

    surface = _surface(text)
    hits = []

    def add(match, owners):
        start, end = match.span()
        # 同一个简称只产生一处提及，抽取阶段不能以候选顺序确定法人。
        entity, kind = next(iter(owners.values())) if len(owners) == 1 else ({}, "ambiguous")
        hits.append({
            "mention": text[start:end], "start": start, "end": end,
            "context": _context(text, start, end), "match_type": kind,
            "entity_id": entity.get("entity_id"), "security_code": entity.get("security_code"),
            "standard_name": entity.get("standard_name"),
        })

    if names:
        # 最左最长匹配，保留多次出现的同一名称，允许 PDF 换行断开公司全称。
        variants = (r"\s*".join(map(re.escape, name)) for name in sorted(names, key=len, reverse=True))
        for match in re.finditer("|".join(variants), surface, re.IGNORECASE | re.ASCII):
            suffix = surface[match.end():match.end() + 32]
            if _LONGER_COMPANY.match(suffix):
                continue
            key = re.sub(r"\s+", "", match[0]).lower()
            # 两字截短名若嵌在其他企业或场所名称中极易误报，例如“明阳工业园”。
            if len(key) == 2 and re.match(r"[\u4e00-\u9fff]", suffix):
                continue
            add(match, names[key])
    for match in _CODE.finditer(surface):
        key = match[0].upper()
        if key not in codes:
            continue
        prefix = surface[max(0, match.start() - 24):match.start()]
        if "." not in key and key != surface.strip() and not _CODE_LABEL.search(prefix):
            continue
        add(match, codes[key])
    return sorted(hits, key=lambda hit: hit["start"])


def extract_record(record: dict[str, Any], kb: dict[str, Any], *, row: int = 1) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise ValueError(f"第 {row} 条文档应为 JSON 对象")
    fields = ("content", "clean_text", "title")
    if not any(field in record for field in fields):
        raise ValueError(f"第 {row} 条文档需要 content、clean_text 或 title")
    for field in fields:
        if record.get(field) is not None and not isinstance(record[field], str):
            raise ValueError(f"第 {row} 条文档的 {field} 应为文本")
    source = record.get("source_doc") or record.get("url") or record.get("doc_id") or f"doc-{row}"
    # 有些新闻摘要只包含通用版权声明，需单独保留标题中的主体及其坐标。
    texts = {}
    for field in ("content", "clean_text"):
        raw = record.get(field) or ""
        if clean_text(raw):
            texts[field] = raw
            break
    title = record.get("title") or ""
    if clean_text(title) and not any(title in raw for raw in texts.values()):
        texts["title"] = title
    content = clean_text(" ".join(texts.values()))
    # 输出中的 clean_text 会规范化。回退原文始终在 text_for_alignment 的开头，偏移不变。
    mentions = [
        {**hit, "source_field": "text_for_alignment" if field == "clean_text" else field}
        for field, raw in texts.items() for hit in extract_mentions(raw, kb)
    ]
    features = {name: [term for term in terms if term.lower() in content.lower()]
                for name, terms in FEATURE_TERMS.items()}
    return {
        **record, "source_doc": str(source), "source_row": row,
        "clean_text": content, "text_for_alignment": " ".join(texts.values()),
        "mentions": mentions, "context_features": features,
        "is_noise": bool(record.get("is_noise", len(content) < 8)),
    }


def process(records: list[dict[str, Any]], kb: dict[str, Any]) -> list[dict[str, Any]]:
    """采集归档按清洗后正文和标题去重，保留重复记录的来源。"""
    seen = {}
    for row, record in enumerate(records, 1):
        doc = extract_record(record, kb, row=row)
        key = doc["clean_text"]
        if not key:
            continue
        if key in seen:
            seen[key]["duplicate_sources"].append({"source_row": row, "source_doc": doc["source_doc"]})
        else:
            seen[key] = {**doc, "duplicate_sources": []}
    return list(seen.values())


def document_mentions(records: list[dict[str, Any]], kb: dict[str, Any]) -> list[dict[str, Any]]:
    """转为批量对齐输入，按原始文档逐处追溯，不预填候选或采集目标的身份。"""
    rows = []
    for row, record in enumerate(records, 1):
        doc = extract_record(record, kb, row=row)
        for hit in doc["mentions"]:
            # 对齐表定位的是输入 JSONL 的原字段，不能引用清洗时产生的字段。
            field = "clean_text" if hit["source_field"] == "text_for_alignment" else hit["source_field"]
            rows.append({
                "mention_id": f"doc-{row}-{field}-{hit['start']}-{hit['end']}",
                "source_row": row, "source_doc": doc["source_doc"], "source_field": field,
                "mention": hit["mention"], "context": hit["context"],
                "start": hit["start"], "end": hit["end"],
            })
    if not rows:
        raise ValueError("未找到可对齐的名称或代码。请检查正文、标题及所选参考库。")
    return rows


def read_documents(path: Path) -> list[dict[str, Any]]:
    records = []
    with path.open(encoding="utf-8-sig") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                record = read_json_line(line, line_no)
            except json.JSONDecodeError as exc:
                raise ValueError(f"第 {line_no} 行 JSON 格式错误（第 {exc.colno} 列）") from exc
            except UnicodeEncodeError as exc:
                raise ValueError(f"第 {line_no} 行含有不完整的 Unicode 字符") from exc
            except RecursionError as exc:
                raise ValueError(f"第 {line_no} 行 JSON 嵌套层级过多") from exc
            if not isinstance(record, dict):
                raise ValueError(f"第 {line_no} 行应为一个 JSON 文档对象")
            records.append(record)
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description="抽取文本中的公司实体及上下文特征")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path, default=PROCESSED / "entity_mentions.jsonl")
    parser.add_argument("--kb", type=Path)
    args = parser.parse_args()
    source = args.input or latest_jsonl(RAW / "collection")
    if source is None:
        parser.error("未找到输入 JSONL，请先运行 main.py collect")
    try:
        check_export_path(args.output, source, args.kb)
        records = read_documents(source)
        if args.kb:
            kb = json.loads(args.kb.read_text(encoding="utf-8-sig"))
        else:
            from src.knowledge import load_full_kb
            kb = load_full_kb()
        results = process(records, kb)
        if not results:
            parser.error("输入没有可用正文或标题，原输出文件未修改")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_atomic_text(args.output, "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in results))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"处理 {len(results)} 条文本：{args.output}")


if __name__ == "__main__":
    main()
