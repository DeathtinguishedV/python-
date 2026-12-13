"""对有人工标签的数据计算精确率、召回率、F1，并导出错误案例。"""
from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.aligner_baseline import literal_decision
from src.resolver import resolve_pair
from src.knowledge import load_full_kb
from src.common import BENCHMARK_PATH, KB_PATH, PROCESSED, check_export_path
from src.mention_batch import write_atomic_text


def metrics(gold: list[bool], predicted: list[bool]) -> dict[str, Any]:
    tp = sum(g and p for g, p in zip(gold, predicted))
    fp = sum((not g) and p for g, p in zip(gold, predicted))
    fn = sum(g and (not p) for g, p in zip(gold, predicted))
    tn = sum((not g) and (not p) for g, p in zip(gold, predicted))
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if any(gold) else None
    total = len(gold)
    negatives = fp + tn
    return {"precision": precision, "recall": recall, "f1": f1, "tp": tp, "fp": fp, "fn": fn,
            "tn": tn, "accuracy": (tp + tn) / total if total else None,
            "false_merge_rate": fp / negatives if negatives else None,
            "specificity": tn / negatives if negatives else None}


def _pair_token(value: str) -> str:
    # Punctuation and internal spaces affect code recognition in both names and context.
    return unicodedata.normalize("NFKC", value).strip().upper()


def _is_labeled(row: dict[str, Any]) -> bool:
    return row.get("annotation_status") == "verified" and type(row["gold_same"]) is bool


def evaluate(samples: list[dict[str, Any]], kb: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(samples, list) or not samples:
        raise ValueError("评测数据应为非空 JSON 数组")
    seen_ids = set()
    for row in samples:
        if not isinstance(row, dict) or "gold_same" not in row or type(row["gold_same"]) not in (bool, type(None)):
            raise ValueError("gold_same 必须是 JSON true/false/null")
        for field in ("sample_id", "mention_a", "mention_b"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"每条记录都需要非空文本 {field}")
        if not isinstance(row.get("context", ""), str):
            raise ValueError("context 必须是字符串")
        if "snapshot_version" in row and row["snapshot_version"] != kb.get("snapshot_version"):
            raise ValueError(f"{row['sample_id']} 的参考库版本与当前快照不一致")
        if row["sample_id"] in seen_ids:
            raise ValueError("重复样本编号 " + row["sample_id"])
        seen_ids.add(row["sample_id"])
    by_input: dict[tuple[str, str, str], dict[str, Any]] = {}
    duplicate_sample_ids = []
    for row in samples:
        mentions = sorted((_pair_token(row["mention_a"]), _pair_token(row["mention_b"])))
        key = (*mentions, _pair_token(row.get("context", "")))
        previous = by_input.get(key)
        if previous is None:
            by_input[key] = row
            continue
        if _is_labeled(row) and _is_labeled(previous) and previous["gold_same"] != row["gold_same"]:
            raise ValueError(f"重复输入的人工标签冲突：{previous['sample_id']} 与 {row['sample_id']}")
        if _is_labeled(row) and not _is_labeled(previous):
            by_input[key] = row
            duplicate_sample_ids.append(previous["sample_id"])
        else:
            duplicate_sample_ids.append(row["sample_id"])

    unique_samples = list(by_input.values())
    labeled = [x for x in unique_samples if _is_labeled(x)]
    labeled_ids = {x["sample_id"] for x in labeled}
    pending = [x for x in unique_samples if x["sample_id"] not in labeled_ids]
    common = {"snapshot_version": kb.get("snapshot_version"), "pending_samples": pending}
    if not labeled:
        return {**common, "labeled_count": 0, "message": "评测集中尚无人工核验标签；不生成虚构指标。",
                "sample_count": len(samples), "unique_sample_count": len(unique_samples),
                "duplicate_count": len(duplicate_sample_ids), "duplicate_sample_ids": duplicate_sample_ids,
                "pending_count": len(unique_samples), "baseline": None, "improved": None, "bad_cases": []}
    gold = [bool(x["gold_same"]) for x in labeled]
    base_preds, improved_preds = [], []
    bad_cases, predictions = [], []
    for row, truth in zip(labeled, gold):
        b = literal_decision(row.get("mention_a", ""), row.get("mention_b", ""))
        pair = resolve_pair(row["mention_a"], row["mention_b"], row.get("context", ""), kb)
        improved_a, improved_b = pair["a"], pair["b"]
        pred_b = bool(b["decision"])
        id_a, id_b = improved_a["entity_id"] or "NIL", improved_b["entity_id"] or "NIL"
        pred_i = pair["verdict"] == "SAME"
        base_preds.append(pred_b)
        improved_preds.append(pred_i)
        resolved = pair["verdict"] != "NEEDS_REVIEW"
        predictions.append({"sample_id": row.get("sample_id"), "gold_same": truth,
                            "baseline": pred_b, "improved": pred_i, "resolved": resolved,
                            "verdict": pair["verdict"],
                            "improved_a": id_a, "improved_b": id_b,
                            "mention_a": row.get("mention_a"), "mention_b": row.get("mention_b"),
                            "context": row.get("context", "")})
        if pred_b != truth or pred_i != truth:
            bad_cases.append({"sample_id": row.get("sample_id"), "gold_same": truth,
                              "baseline": pred_b, "improved": pred_i,
                              "improved_a": id_a, "improved_b": id_b,
                              "mention_a": row.get("mention_a"), "mention_b": row.get("mention_b"),
                              "context": row.get("context", "")})
    positive_count = sum(gold)
    return {**common, "sample_count": len(samples), "unique_sample_count": len(unique_samples),
            "duplicate_count": len(duplicate_sample_ids), "duplicate_sample_ids": duplicate_sample_ids,
            "labeled_count": len(labeled), "pending_count": len(unique_samples) - len(labeled),
            "positive_count": positive_count, "negative_count": len(labeled) - positive_count,
            "limitations": (["当前人工核验集没有同一主体正例，召回率和 F1 不适用。",
                            "样本由参考名单构建，属于名单内检验，不能据此推断开放域泛化能力。"]
                           if positive_count == 0 else ["样本由参考名单构建，属于名单内检验。"]),
            "nil_policy": "任一提及为 NIL 时不合并；同时单独报告覆盖率，避免把弃权等同于成功消歧。",
            "resolved_pair_count": sum(x["resolved"] for x in predictions),
            "abstained_pair_count": sum(not x["resolved"] for x in predictions),
            "coverage": sum(x["resolved"] for x in predictions) / len(labeled),
            "baseline": metrics(gold, base_preds), "improved": metrics(gold, improved_preds),
            "bad_cases": bad_cases, "predictions": predictions,
            "llm_baseline": {"status": "not_run", "reason": "默认离线实验；需另行配置接口并显式运行。"}}


def plot_metrics(report: dict[str, Any], output: Path) -> Path | None:
    if not report.get("labeled_count"):
        return None
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    methods = ["baseline", "improved"]
    keys = ("accuracy", "specificity", "false_merge_rate") if report.get("positive_count", 0) == 0 else ("precision", "recall", "f1")
    labels = ["Accuracy", "Specificity", "False merge rate"] if keys[0] == "accuracy" else ["Precision", "Recall", "F1"]
    values = [[report[name][key] or 0.0 for key in keys] for name in methods]
    fig, ax = plt.subplots(figsize=(7, 4.2))
    width = 0.34
    positions = list(range(len(labels)))
    ax.bar([x - width / 2 for x in positions], values[0], width, label="Baseline", color="#8497B0")
    ax.bar([x + width / 2 for x in positions], values[1], width, label="Reference KB")
    ax.set_xticks(positions, labels)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Score")
    ax.set_title("Entity Alignment Evaluation")
    ax.grid(axis="y", alpha=0.2)
    ax.legend(frameon=False)
    fig.tight_layout()
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=160)
    plt.close(fig)
    return output


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--benchmark", type=Path, default=BENCHMARK_PATH)
    parser.add_argument("--kb", type=Path, default=KB_PATH)
    parser.add_argument("--output", type=Path, default=PROCESSED / "evaluation.json")
    args = parser.parse_args()
    try:
        check_export_path(args.output, args.benchmark, args.kb)
        samples = json.loads(args.benchmark.read_text(encoding="utf-8-sig"))
        report = evaluate(samples, load_full_kb(args.kb))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_atomic_text(args.output, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    chart_path = args.output.with_name(args.output.stem + "_metrics.png")
    chart = plot_metrics(report, chart_path)
    if not chart and chart_path.is_file():
        from datetime import datetime
        chart_path.rename(chart_path.with_suffix(f".previous-{datetime.now():%Y%m%d-%H%M%S-%f}.png"))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if chart:
        print(f"指标对比图：{chart}")


if __name__ == "__main__":
    main()
