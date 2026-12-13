"""对有人工标签的数据计算精确率、召回率、F1，并导出错误案例。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.aligner_baseline import literal_decision
from src.aligner_improved import align
from src.common import BENCHMARK_PATH, KB_PATH, PROCESSED, normalize_text, write_json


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


def evaluate(samples: list[dict[str, Any]], kb: dict[str, Any]) -> dict[str, Any]:
    unique_samples: list[dict[str, Any]] = []
    by_input: dict[tuple[str, str, str], dict[str, Any]] = {}
    duplicate_sample_ids = []
    for row in samples:
        mentions = sorted((normalize_text(row.get("mention_a", "")),
                           normalize_text(row.get("mention_b", ""))))
        key = (*mentions, normalize_text(row.get("context", "")))
        previous = by_input.get(key)
        if previous is None:
            by_input[key] = row
            unique_samples.append(row)
            continue
        if previous.get("gold_same") != row.get("gold_same"):
            raise ValueError(
                f"重复输入的人工标签冲突：{previous.get('sample_id')} 与 {row.get('sample_id')}"
            )
        duplicate_sample_ids.append(row.get("sample_id"))

    invalid = [x.get("sample_id") for x in samples if x.get("gold_same") is not None
               and type(x["gold_same"]) is not bool]
    if invalid:
        raise ValueError(f"gold_same 必须是 JSON true/false/null：{invalid}")
    labeled = [x for x in unique_samples if type(x.get("gold_same")) is bool]
    if not labeled:
        return {"labeled_count": 0, "message": "评测集中尚无人工核验标签；不生成虚构指标。",
                "sample_count": len(samples), "unique_sample_count": len(unique_samples),
                "duplicate_count": len(duplicate_sample_ids), "duplicate_sample_ids": duplicate_sample_ids,
                "pending_count": len(unique_samples), "baseline": None, "improved": None, "bad_cases": []}
    gold = [bool(x["gold_same"]) for x in labeled]
    base_preds, improved_preds = [], []
    bad_cases, predictions = [], []
    for row, truth in zip(labeled, gold):
        b = literal_decision(row.get("mention_a", ""), row.get("mention_b", ""))
        improved_a = align(row.get("mention_a", ""), row.get("context", ""), kb)
        improved_b = align(row.get("mention_b", ""), row.get("context", ""), kb)
        pred_b = bool(b["decision"])
        id_a, id_b = improved_a.get("decision"), improved_b.get("decision")
        pred_i = id_a not in (None, "NIL") and id_a == id_b
        base_preds.append(pred_b)
        improved_preds.append(pred_i)
        resolved = id_a not in (None, "NIL") and id_b not in (None, "NIL")
        predictions.append({"sample_id": row.get("sample_id"), "gold_same": truth,
                            "baseline": pred_b, "improved": pred_i, "resolved": resolved,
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
    return {"sample_count": len(samples), "unique_sample_count": len(unique_samples),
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
            "pending_samples": [x for x in samples if x.get("gold_same") is None],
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
    samples = json.loads(args.benchmark.read_text(encoding="utf-8"))
    kb = json.loads(args.kb.read_text(encoding="utf-8"))
    report = evaluate(samples, kb)
    write_json(args.output, report)
    chart = plot_metrics(report, args.output.with_name("evaluation_metrics.png"))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if chart:
        print(f"指标对比图：{chart}")


if __name__ == "__main__":
    main()
