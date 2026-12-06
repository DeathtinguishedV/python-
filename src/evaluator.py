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
from src.common import BENCHMARK_PATH, KB_PATH, write_json


def metrics(gold: list[bool], predicted: list[bool]) -> dict[str, float | int]:
    tp = sum(g and p for g, p in zip(gold, predicted))
    fp = sum((not g) and p for g, p in zip(gold, predicted))
    fn = sum(g and (not p) for g, p in zip(gold, predicted))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "tp": tp, "fp": fp, "fn": fn}


def evaluate(samples: list[dict[str, Any]], kb: dict[str, Any]) -> dict[str, Any]:
    labeled = [x for x in samples if x.get("gold_same") is not None]
    if not labeled:
        return {"labeled_count": 0, "message": "评测集中尚无人工核验标签；不生成虚构指标。",
                "pending_count": len(samples), "baseline": None, "improved": None, "bad_cases": []}
    gold = [bool(x["gold_same"]) for x in labeled]
    base_preds, improved_preds = [], []
    bad_cases = []
    for row, truth in zip(labeled, gold):
        b = literal_decision(row.get("mention_a", ""), row.get("mention_b", ""))
        improved_a = align(row.get("mention_a", ""), row.get("context", ""), kb)
        improved_b = align(row.get("mention_b", ""), row.get("context", ""), kb)
        pred_b = bool(b["decision"])
        id_a, id_b = improved_a.get("decision"), improved_b.get("decision")
        pred_i = id_a not in (None, "NIL") and id_a == id_b
        base_preds.append(pred_b)
        improved_preds.append(pred_i)
        if pred_b != truth or pred_i != truth:
            bad_cases.append({"sample_id": row.get("sample_id"), "gold_same": truth,
                              "baseline": pred_b, "improved": pred_i,
                              "improved_a": id_a, "improved_b": id_b,
                              "mention_a": row.get("mention_a"), "mention_b": row.get("mention_b"),
                              "context": row.get("context", "")})
    return {"labeled_count": len(labeled), "pending_count": len(samples) - len(labeled),
            "baseline": metrics(gold, base_preds), "improved": metrics(gold, improved_preds),
            "bad_cases": bad_cases}


def plot_metrics(report: dict[str, Any], output: Path) -> Path | None:
    if not report.get("labeled_count"):
        return None
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    methods = ["baseline", "improved"]
    labels = ["Precision", "Recall", "F1"]
    values = [[report[name][key] for key in ("precision", "recall", "f1")] for name in methods]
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
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "processed" / "evaluation.json")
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
