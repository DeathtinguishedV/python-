#!/usr/bin/env python3
"""采集、清洗并抽取企业实体上下文特征，输入为企业实体对齐名单工作簿。"""

from __future__ import annotations

import argparse
import csv
from contextlib import closing
import html
import json
import re
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

UA = "FinancialTextResearchBot/1.0 (public company disclosure research)"
CNINFO_QUERY = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
CNINFO_ORG_LIST = "https://www.cninfo.com.cn/new/data/szse_stock.json"
SOURCES = ("cninfo", "bing_news", "workbook_trace")
NOISE_PATTERNS = [
    re.compile(r"<[^>]+>"),
    re.compile(r"(点击查看|扫码关注|风险提示：股市有风险.*)$"),
    re.compile(r"[\u200b-\u200f\ufeff]"),
    re.compile(r"[ \t\r\f\v]+"),
]
BOILERPLATE = ("证券代码", "证券简称", "公告编号", "本公司及董事会全体成员", "特此公告")
FEATURE_TERMS = {
    "股权控制": ("控股股东", "实际控制人", "持股", "股权", "子公司", "母公司", "收购", "并购"),
    "产品业务": ("产品", "主营业务", "封装测试", "晶圆", "半导体设备", "电路板", "芯片", "电子元件"),
    "供应链关系": ("供应商", "客户", "经销", "采购", "销售", "设备供应", "代工"),
    "地域": ("注册地址", "注册地", "总部", "位于", "沈阳", "上海", "深圳", "合肥", "苏州", "潮州", "惠州"),
    "公告角色": ("发行人", "申请人", "保荐人", "审计机构", "中介机构", "关联方"),
}


def http_bytes(url: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> bytes:
    request_headers = {"User-Agent": UA, "Accept": "*/*"}
    request_headers.update(headers or {})
    request = Request(url, data=data, headers=request_headers)
    with urlopen(request, timeout=30) as response:
        return response.read()


def http_json(url: str, data: dict[str, Any] | None = None) -> Any:
    payload = urlencode(data).encode() if data is not None else None
    headers = {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"} if payload else {}
    return json.loads(http_bytes(url, payload, headers).decode("utf-8", errors="replace"))


def read_workbook(path: Path) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    import openpyxl

    with closing(openpyxl.load_workbook(path, read_only=True, data_only=True)) as book:
        return _read_sheets(book)


def _read_sheets(book: Any) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    targets: list[dict[str, str]] = []
    pairs: list[dict[str, str]] = []
    traces: list[dict[str, str]] = []
    for sheet, target in ((book["建议目标"], targets), (book["精选配对"], pairs), (book["来源与追溯"], traces)):
        rows = sheet.iter_rows(values_only=True)
        headers: list[str] | None = None
        for row in rows:
            values = ["" if v is None else str(v).strip() for v in row]
            if not any(values):
                continue
            if headers is None:
                if values[0] in ("目标简称", "编号", "配对编号"):
                    headers = values
                continue
            if len(values) < len(headers) or values[0].startswith("说明"):
                continue
            target.append(dict(zip(headers, values)))
    return targets, pairs, traces


def cninfo_org_map() -> dict[str, str]:
    result: dict[str, str] = {}
    for url in (CNINFO_ORG_LIST, "https://www.cninfo.com.cn/new/data/szse_stock_new.json"):
        try:
            raw = http_json(url)
            items = raw if isinstance(raw, list) else raw.get("stockList", [])
            for item in items:
                code = str(item.get("证券代码") or item.get("code") or item.get("secCode") or "")
                org = str(item.get("orgId") or item.get("orgid") or item.get("orgIdStr") or "")
                if code and org:
                    result[code.zfill(6)] = org
        except Exception:
            continue
        if result:
            break
    return result


def fetch_cninfo(code: str, org_id: str, name: str, start_date: str, end_date: str, limit: int) -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    market = "sse" if code.startswith(("6", "9")) else "szse"
    plate = "sh" if market == "sse" else "sz"
    records: list[dict[str, Any]] = []
    for page in range(1, max(2, limit // 30 + 2)):
        params = {
            "pageNum": page, "pageSize": 30, "column": market, "tabName": "fulltext",
            "plate": plate, "stock": f"{code},{org_id}" if org_id else code,
            "searchkey": name, "secid": "", "category": "", "seDate": f"{start_date}~{end_date}",
            "sortName": "", "sortType": "", "isHLtitle": "true",
        }
        data = http_json(CNINFO_QUERY, params)
        for item in data.get("announcements") or []:
            title = html.unescape(item.get("announcementTitle", "")).strip()
            adjunct = item.get("adjunctUrl", "")
            if not title or not adjunct:
                continue
            url = "https://static.cninfo.com.cn/" + adjunct.lstrip("/")
            pdf_text, content_status = fetch_pdf_text(url)
            records.append({
                "source": "cninfo", "source_name": "巨潮资讯公告",
                "title": title, "url": url, "published_at": item.get("announcementTime", ""),
                "entity_code": code, "entity_name": item.get("secName", name),
                "content": pdf_text, "content_status": content_status,
            })
            if len(records) >= limit:
                return records
        if not data.get("hasMore"):
            break
        time.sleep(0.8)
    return records


def fetch_pdf_text(url: str) -> tuple[str, str]:
    """提取公开公告 PDF 文本；缺少解析库或扫描件时保留来源记录。"""
    try:
        from io import BytesIO

        pdf_bytes = http_bytes(url, headers={"Accept": "application/pdf"})
        try:
            import pymupdf

            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            text = "\n".join(page.get_text() for page in doc)
        except ImportError:
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(pdf_bytes))
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        return text, "pdf_text" if text.strip() else "pdf_no_text_or_scanned"
    except ImportError:
        return "", "pdf_library_not_installed"
    except Exception as exc:
        return "", f"pdf_extract_error:{type(exc).__name__}"


def fetch_bing_news(query: str, start_date: str, limit: int) -> list[dict[str, Any]]:
    rss = "https://www.bing.com/news/search?" + urlencode({
        "q": query, "format": "rss", "qft": f"interval={start_date}..{datetime.now():%Y-%m-%d}",
    })
    root = ET.fromstring(http_bytes(rss, headers={"Accept": "application/rss+xml"}))
    rows = []
    for item in root.findall(".//item")[:limit]:
        rows.append({
            "source": "bing_news", "source_name": "Bing News RSS",
            "title": html.unescape(item.findtext("title", "")),
            "url": item.findtext("link", ""),
            "published_at": item.findtext("pubDate", ""),
            "entity_code": "", "entity_name": query,
            "content": html.unescape(item.findtext("description", "")),
            "content_status": "search_snippet",
        })
    return rows


def clean_text(value: str) -> str:
    text = html.unescape(value or "")
    text = unicodedata.normalize("NFKC", text)
    for pattern in NOISE_PATTERNS:
        text = pattern.sub(" ", text)
    text = re.sub(r"[\u3000 ]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip(" \n\t|·")


def content_quality(record: dict[str, Any]) -> tuple[bool, str]:
    text = record.get("clean_text", "")
    if len(text) < 20:
        return True, "文本过短或仅有标题/检索摘要"
    if len(set(text)) < 8:
        return True, "重复字符噪声"
    boilerplate_hits = sum(term in text for term in BOILERPLATE)
    if boilerplate_hits >= 3 and len(text) < 160:
        return True, "公告模板噪声占比高"
    return False, ""


def extract_features(record: dict[str, Any], aliases: list[str], codes: list[str]) -> dict[str, Any]:
    text = record.get("clean_text", "")
    mentions = sorted({alias for alias in aliases if alias and alias in text}, key=lambda x: (-len(x), x))
    ticker_mentions = sorted({
        code for code in codes if code and re.search(
            rf"(?:证券代码|股票代码)\s*(?:为|是)?\s*[:：]?\s*{re.escape(code)}(?![A-Za-z0-9_.])"
            rf"|(?<![A-Za-z0-9_.]){re.escape(code)}\.(?:SH|SZ|BJ)(?![A-Za-z0-9_])", text, re.IGNORECASE)
    })
    contexts: list[dict[str, str]] = []
    for alias in mentions:
        for match in list(re.finditer(re.escape(alias), text))[:8]:
            contexts.append({"mention": alias, "context": text[max(0, match.start()-100):min(len(text), match.end()+100)]})
    return {
        "entity_mentions": mentions,
        "ticker_mentions": ticker_mentions,
        "context_windows": contexts,
        "context_features": {label: [term for term in terms if term in text] for label, terms in FEATURE_TERMS.items()},
    }


def write_outputs(records: list[dict[str, Any]], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    jsonl_path = out_dir / f"financial_text_{stamp}.jsonl"
    csv_path = out_dir / f"financial_text_{stamp}.csv"
    jsonl_path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    fields = ["source", "source_name", "published_at", "title", "url", "entity_code", "entity_name",
              "clean_text", "is_noise", "noise_reason", "entity_mentions", "ticker_mentions",
              "context_windows", "context_features", "content_status"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in records:
            writer.writerow({key: json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (list, dict)) else row.get(key, "") for key in fields})
    print(f"JSONL: {jsonl_path.resolve()}\nCSV: {csv_path.resolve()}\n记录数: {len(records)}")


def collection_targets(
    targets: list[dict[str, str]], pairs: list[dict[str, str]],
) -> dict[str, dict[str, str]]:
    """包含精选配对两侧所有可按证券代码采集的主体。"""
    entities = {}
    for row in targets:
        code = row["证券代码"].split(".")[0]
        entities[code] = {"name": row["企业全称"], "code": code, "short": row["目标简称"]}
    for row in pairs:
        for side in ("目标", "干扰方"):
            code = row.get(f"{side}代码", "").split(".")[0]
            name = row.get(f"{side}全称", "")
            if re.fullmatch(r"\d{6}", code) and name:
                entities.setdefault(code, {"name": name, "code": code, "short": row.get(f"{side}简称") or name})
    return entities


def main() -> int:
    parser = argparse.ArgumentParser(description="从名单工作簿采集金融文本并抽取待对齐实体上下文。")
    parser.add_argument("--input", type=Path, required=True, help="企业实体对齐名单筛选.xlsx")
    parser.add_argument("--output-dir", type=Path, default=Path("financial_text_data"))
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--per-entity", type=int, default=30)
    parser.add_argument("--targets-only", action="store_true", help="只采集建议目标，默认包含精选配对双方的上市主体")
    parser.add_argument("--offline", action="store_true", help="仅清洗工作簿来源追溯记录，不联网采集")
    args = parser.parse_args()
    start_date = (datetime.now() - timedelta(days=args.days)).strftime("%Y-%m-%d")
    end_date = datetime.now().strftime("%Y-%m-%d")
    targets, pairs, traces = read_workbook(args.input)
    entities = collection_targets(targets, [] if args.targets_only else pairs)

    records: list[dict[str, Any]] = []
    for row in traces:
        url = row.get("网址或原工作簿行号", "")
        if url.startswith("http"):
            records.append({"source": "workbook_trace", "source_name": row.get("来源类型", "工作簿追溯"),
                            "published_at": "", "title": "", "url": url, "entity_code": "",
                            "entity_name": row.get("配对编号", ""), "content": "", "content_status": "trace_only"})

    if not args.offline:
        orgs = cninfo_org_map()
        for code, entity in entities.items():
            print(f"采集 {entity['name']} ({code})")
            try:
                records.extend(fetch_cninfo(code, orgs.get(code, ""), entity["name"], start_date, end_date, args.per_entity))
            except Exception as exc:
                print(f"巨潮资讯失败 {code}: {exc}")
            try:
                query = f"\"{entity['name']}\""
                records.extend(fetch_bing_news(query, start_date, min(10, args.per_entity)))
            except Exception as exc:
                print(f"新闻检索失败 {code}: {exc}")
            time.sleep(1.0)

    unique: dict[tuple[str, str], dict[str, Any]] = {}
    all_aliases = [v for entity in entities.values() for v in (entity["name"], entity["short"])]
    all_codes = list(entities)
    for row in records:
        row["clean_text"] = clean_text(row.get("content", "") + " " + row.get("title", ""))
        if row.get("content_status") == "trace_only":
            row["is_noise"], row["noise_reason"] = False, ""
        else:
            row["is_noise"], row["noise_reason"] = content_quality(row)
        row.update(extract_features(row, all_aliases, all_codes))
        key = (row.get("source", ""), row.get("url", "") or row.get("clean_text", ""))
        unique.setdefault(key, row)
    write_outputs(list(unique.values()), args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
