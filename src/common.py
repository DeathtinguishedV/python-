"""项目共享的路径、文本规范化和数据读写函数。"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

BUNDLE_ROOT = Path(__file__).resolve().parents[1]
ROOT = Path(os.environ.get("FIN_ENTITY_HOME") or BUNDLE_ROOT)
DATA = ROOT / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
KB_PATH = DATA / "reference_kb.json"
BENCHMARK_PATH = ROOT / "benchmark" / "alignment_test_set_verified.json"
COURSE_KB_PATH = DATA / "course_reference_kb.json"
# The desktop data directory excludes the built-in examples and review candidates.
MENTION_BENCHMARK_PATH = BUNDLE_ROOT / "benchmark" / "mention_eval.csv"
DEMO_MENTIONS_PATH = BUNDLE_ROOT / "demo" / "mentions.csv"


def load_course_kb() -> dict[str, Any]:
    return json.loads(COURSE_KB_PATH.read_text(encoding="utf-8"))


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    text = re.sub(r"<[^>]*>", "", text)
    return re.sub(r"[\W_]+", "", text, flags=re.UNICODE)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def latest_jsonl(folder: Path) -> Path | None:
    files = sorted(folder.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(v.strip() for v in values if v and v.strip()))


def spreadsheet_safe_value(value: Any) -> Any:
    """Protect formula-like cells in downloads, including indented values."""
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def check_export_path(output: Path, *inputs: Path | None) -> None:
    """Keep user-selected exports separate from their inputs and both data homes."""
    destination = output.resolve()
    if any(path is not None and destination == path.resolve() for path in inputs):
        raise ValueError("请为结果选择其他路径，避免覆盖输入文件")
    resources = (
        "data/reference_kb.json", "data/course_reference_kb.json", "data/identity_registry.json",
        "data/social_credit_code_sources.csv", "benchmark/mention_eval.csv",
        "benchmark/alignment_test_set.json", "benchmark/alignment_test_set_verified.json",
        "benchmark/positive_pair_candidates.json", "benchmark/full_out_of_kb_candidates.csv",
        "demo/mentions.csv", "demo/template.csv", "demo/template.json",
        "demo/announcements.json", "demo/agent.jsonl",
    )
    for root in {ROOT.resolve(), BUNDLE_ROOT}:
        if (any(destination == (root / name).resolve() for name in resources)
                or (destination.exists() and destination.is_relative_to((root / 'data/raw').resolve()))):
            raise ValueError("导出文件不能覆盖参考库、原始数据、标注或示例，请另选文件名")
