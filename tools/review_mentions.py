"""Prepare independent review sheets and merge only documented, matching decisions."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common import MENTION_BENCHMARK_PATH, load_course_kb, normalize_text, spreadsheet_safe_value
from src.mention_batch import EVIDENCE_COLUMNS, REQUIRED_COLUMNS, read_mentions_csv, render_csv
from src.mention_evaluation import SCENARIO_STATUS, _review_token, evaluate_mentions


INPUTS = (*REQUIRED_COLUMNS, *EVIDENCE_COLUMNS)
FROZEN = (*INPUTS, "extra_source", "snapshot_version", "reviewer_id")
ANSWERS = ("scenario", "expected_entity_id", "source_location", "reason")


def _read(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return read_mentions_csv(stream.read())


def _reviewers(first: str, second: str) -> None:
    ids = [_review_token(first), _review_token(second)]
    hidden = any(unicodedata.category(c).startswith("C") for c in first + second)
    if hidden or not all(ids) or ids[0] == ids[1] or any(spreadsheet_safe_value(v) != v for v in ids):
        raise ValueError("请提供两位不同复核者的有效标识")


def _sheet(rows: list[dict], kb: dict, reviewer: str) -> dict[str, dict]:
    # Opaque per-reviewer IDs hide scenario ordering and detect stale source/snapshot data.
    digest = hashlib.sha256(json.dumps(kb, sort_keys=True).encode())
    result = {}
    for row in rows:
        fields = {name: row[name] for name in INPUTS}
        fields.update(reviewer_id=reviewer, snapshot_version=kb["snapshot_version"],
                      extra_source=" ".join(re.findall(r"https?://[^\s，。；]+", row["annotation_note"])))
        key = digest.copy()
        key.update(json.dumps(fields, sort_keys=True).encode())
        fields["mention_id"] = "R-" + key.hexdigest()[:16]
        result[row["mention_id"]] = fields
    return result


def _write_new(path: Path, text: str) -> None:
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        stream.write(text)


def prepare(folder: Path, reviewers: list[str]) -> tuple[Path, Path]:
    _reviewers(*reviewers)
    _, rows = _read(MENTION_BENCHMARK_PATH)
    kb = load_course_kb()
    folder.mkdir(parents=True, exist_ok=True)
    paths = folder / "reviewer_1.csv", folder / "reviewer_2.csv"
    for path in paths:
        if path.exists():
            raise FileExistsError(f"{path} 已存在，请选择新目录")
    for path, reviewer in zip(paths, reviewers, strict=True):
        sheet = _sheet(rows, kb, reviewer)
        shuffled = sorted(sheet.values(), key=lambda row: row["mention_id"])
        _write_new(path, render_csv([*FROZEN, *ANSWERS], shuffled, spreadsheet_safe=True))
    return paths


def _read_review(path: Path, rows: list[dict], kb: dict):
    columns, submitted = _read(path)
    if set(columns) != set(FROZEN + ANSWERS):
        raise ValueError(f"{path} 字段被修改，请使用原始盲审表")
    reviewer = submitted[0]["reviewer_id"]
    expected = _sheet(rows, kb, reviewer)
    by_id = {r["mention_id"]: r for r in submitted}
    if set(by_id) != {r["mention_id"] for r in expected.values()}:
        raise ValueError(f"{path} 编号不完整，或与当前复核人、输入、参考库不匹配")
    valid_ids = {e["entity_id"] for e in kb["entities"]}
    reviewed = {}
    for original_id, fixed in expected.items():
        row = by_id[fixed["mention_id"]]
        where = f"{path} {row['mention_id']}"
        if any(row[k] != spreadsheet_safe_value(fixed[k]) for k in FROZEN):
            raise ValueError(f"{where} 的原始输入被修改")
        scenario, entity, location, reason = (row[k].strip() for k in ANSWERS)
        if not any((scenario, entity, location, reason)):
            continue
        if scenario not in SCENARIO_STATUS or not location or not reason:
            raise ValueError(f"{where} 需要正确的场景、原文位置和判断依据")
        allowed_ids = valid_ids if SCENARIO_STATUS[scenario] == "ALIGNED" else {""}
        if entity not in allowed_ids:
            raise ValueError(f"{where} 的实体 ID 与场景或参考库不匹配")
        reviewed[original_id] = scenario, entity, f"{location}，{reason}"
    return reviewer, reviewed


def merge(first: Path, second: Path, output: Path) -> dict:
    kb = load_course_kb()
    columns, rows = _read(MENTION_BENCHMARK_PATH)
    name_a, a = _read_review(first, rows, kb)
    name_b, b = _read_review(second, rows, kb)
    _reviewers(name_a, name_b)
    for row in rows:
        left, right = a.get(row["mention_id"]), b.get(row["mention_id"])
        row.update(snapshot_version=kb["snapshot_version"], reviewer_1="", reviewer_2="",
                   expected_entity_id="", expected_status="", annotation_status="pending",
                   annotation_note="两份复核尚未完成")
        if left and right:
            if left[:2] != right[:2]:
                row["annotation_note"] = "存在分歧，需复核两份原始表"
                continue
            row.update(scenario=left[0], expected_status=SCENARIO_STATUS[left[0]],
                       expected_entity_id=left[1], annotation_status="verified",
                       reviewer_1=name_a, reviewer_2=name_b,
                       annotation_note=f"复核一：{left[2]}。复核二：{right[2]}")
    text = render_csv([*columns, "snapshot_version"], rows)
    report = evaluate_mentions(text, kb)
    _write_new(output, text)
    return report


def check_full() -> dict[str, str]:
    """Find course out-of-KB candidates that now have an exact catalog name."""
    from src.knowledge import load_full_kb

    names = {normalize_text(name) for row in load_full_kb()["entities"]
             for name in (row["standard_name"], *row["aliases"], *row["historical_names"])}
    _, rows = _read(MENTION_BENCHMARK_PATH)
    return {r["mention_id"]: r["mention"] for r in rows
            if r["scenario"] == "out_of_kb" and normalize_text(r["mention"]) in names}


def main() -> None:
    parser = argparse.ArgumentParser(description="六家课程快照双人独立核验")
    commands = parser.add_subparsers(dest="command", required=True)
    sheets = commands.add_parser("prepare", help="生成两份盲审表")
    sheets.add_argument("--reviewers", nargs=2, required=True)
    sheets.add_argument("--out-dir", type=Path, required=True)
    consensus = commands.add_parser("merge", help="合并双人共识，保留未决样本")
    for name in ("first", "second", "output"):
        consensus.add_argument("--" + name, type=Path, required=True)
    commands.add_parser("check-full", help="检查扩库后需要替换的库外样本")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            print(*prepare(args.out_dir, args.reviewers), sep="\n")
        elif args.command == "merge":
            report = merge(args.first, args.second, args.output)
            print(f"已核验 {report['verified_count']} 条，待核验 {report['pending_count']} 条。"
                  f"可正式评测：{'是' if report['ready'] else '否'}")
        else:
            for record, name in check_full().items():
                print(f"{record} {name} 已收录，请另选库外材料")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
