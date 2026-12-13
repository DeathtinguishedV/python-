"""从仓库归档的两份公告各选取一个真实提及，生成可直接上传的 JSON。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.common import load_course_kb
from src.entity_extractor import document_mentions, read_documents


def make_examples() -> list[dict]:
    archive = ROOT / "data/raw/collection/financial_text_20261205_191701.jsonl"
    records = read_documents(archive)
    mentions = document_mentions(records, load_course_kb())
    examples = []
    for filename, name in [("1225707608.PDF", "通富微电"), ("1225705950.PDF", "通富微电子股份有限公司")]:
        hit = next(row for row in mentions if row["source_doc"].endswith(filename) and row["mention"] == name)
        examples.append({**hit, "title": records[hit["source_row"] - 1]["title"]})
    return examples


if __name__ == "__main__":
    result = json.dumps(make_examples(), ensure_ascii=False, indent=2)
    Path(__file__).with_name("announcements.json").write_text(result + "\n", encoding="utf-8")
