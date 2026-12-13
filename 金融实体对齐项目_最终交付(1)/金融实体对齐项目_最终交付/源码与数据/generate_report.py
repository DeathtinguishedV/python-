"""重新评测并生成可复现的中文实验报告及逐条结果表。"""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

from src.common import BENCHMARK_PATH, KB_PATH, PROCESSED, RAW, ROOT, latest_jsonl, read_jsonl, spreadsheet_safe_value, write_json
from src.evaluator import evaluate, plot_metrics


def main():
    kb = json.loads(KB_PATH.read_text(encoding="utf-8"))
    samples = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
    report = evaluate(samples, kb)
    write_json(PROCESSED / "evaluation.json", report)
    plot_metrics(report, PROCESSED / "evaluation_metrics.png")
    rows = report["predictions"]
    with (PROCESSED / "evaluation_predictions.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(
            {key: spreadsheet_safe_value(value) for key, value in row.items()}
            for row in rows
        )
    raw_file = latest_jsonl(RAW / "collection")
    raw = read_jsonl(raw_file) if raw_file else []
    processed = read_jsonl(PROCESSED / "entity_mentions.jsonl")
    counts = Counter(row.get("source", "unknown") for row in raw)
    base, improved = report["baseline"], report["improved"]
    content = f"""# 基于外部参考知识库的中文金融实体对齐与消歧：实验报告

## 目标与实现

面向“一企多名”和“近名异企”，采用公开金融文本采集、文本清洗、实体提及抽取、知识库对齐与人工核验评测的模块化流程。交付包括原始数据、处理数据、源码、Windows 桌面 exe、网页演示源码及构建和测试脚本。

字面基线采用归一化后的 SequenceMatcher 字符序列相似度，固定阈值 0.78；这不是严格的 Levenshtein 编辑距离。增强方案优先识别全称、证券代码、信用代码和别名；未命中时使用字符 2–4 gram TF-IDF 召回，再结合行业、业务及地域线索排序。候选分差低于 0.08 时保留 NIL；召回分数阈值为 0.38。共享简称存在多个精确候选时保留歧义，不按候选顺序强行选择。

默认离线执行，未训练语义 Embedding 模型。本轮未运行纯 LLM 基线或证据 LLM 精排；源码保留可选接口，不将其计作完成的实验。知识库中未核验的高管、子公司等字段仍保留为空，不生成虚构档案。

## 数据与来源

- 原始记录 {len(raw)} 条：{json.dumps(dict(counts), ensure_ascii=False)}。
- 工作簿来源追溯记录仅保留链接，不视作已采集正文。公告包含 PDF 文本或提取状态；新闻来源为 RSS 标题/摘要。
- 公告 PDF 成功提取文本 {sum(r.get('content_status') == 'pdf_text' for r in raw)} 条；无文本或扫描件 {sum(r.get('content_status') == 'pdf_no_text_or_scanned' for r in raw)} 条。
- 清洗去重后文本 {len(processed)} 条，提取实体提及 {sum(len(r.get('mentions', [])) for r in processed)} 处。原始数据未覆盖，追溯记录仍可回查。
- 参考实体 {len(kb['entities'])} 个，已填信用代码 {sum(bool(e.get('entity_id')) for e in kb['entities'])} 个；2 个境外主体不适用。逐条来源位于 `data/social_credit_code_sources.csv`。

## 人工核验集

用户提供 `alignment_test_set_verified.json`，共 {len(samples)} 条，原文件和标注备注保持不变。按名称对（不区分 A/B 顺序）及上下文规范化后，共 {report['unique_sample_count']} 个独立输入；{report['duplicate_count']} 条重复输入只保留首次记录用于计分，编号见 `data/processed/evaluation.json` 的 `duplicate_sample_ids`。其中 {report['labeled_count']} 条负例参与计分，{report['pending_count']} 个独立输入的空标签排除。原始待核验记录为 P20-2、P20-3、P20-4；P20-3 与 P20-4 是重复输入，仅计一次。

当前人工核验集没有同一主体正例。Recall 与 F1 不适用，未定义指标保存为 JSON null；Precision 在增强方案未预测任何合并时亦不适用。不能把这批负例结果称为完整实体对齐能力评测。

## 量化结果

| 方法 | 负例误合并数 | 不合并准确率 | 误合并率 | 双侧解析覆盖率 |
| --- | ---: | ---: | ---: | ---: |
| 字面基线 | {base['fp']} / {report['labeled_count']} | {base['accuracy']:.2%} | {base['false_merge_rate']:.2%} | 不适用 |
| 知识库增强 | {improved['fp']} / {report['labeled_count']} | {improved['accuracy']:.2%} | {improved['false_merge_rate']:.2%} | {report['coverage']:.2%} |

NIL 策略是不合并。增强方案中双侧均解析的记录为 {report['resolved_pair_count']} 条，保留待复核的记录为 {report['abstained_pair_count']} 条；表中的“不合并准确率”包含待复核样本的不合并行为，并不表示每条都完成主体识别。逐条输出见 `data/processed/evaluation_predictions.csv`。

## 错误案例与改进来源

基线会因长江证券/长城证券、中信证券/中信建投证券等名称高度相似而发生误合并。改进方案利用独立企业身份代码区分。早期知识库解析遗漏了原工作簿“精选配对”中的目标简称，本轮修复了解析器并重新导入；逐条别名变更见 `data/processed/kb_alias_updates.json`。此修复使用原工作簿字段，没有将 `gold_same` 或核验备注输入匹配算法。

共享简称“三环集团”在多个主体之间存在歧义；在缺少绑定到具体提及的证据时应继续复核。P19-3、P19-4 的 A 侧因此保留 NIL；P20-2、P20-3、P20-4 本身没有确定人工标签，单独保留。

## 解释边界

知识库与评测集来自同一份名单，这是一轮名单内检验，并非独立测试集泛化验证。当前以公告、新闻摘要和来源链接为主，不声称完成研报全文采集，也不声称覆盖同名高管消歧。后续应补充独立人工正例、真实跨文档上下文和人员实体标注，再执行分组留出评测及 LLM 对比。

## 复现

```powershell
pip install -r requirements.txt
python main.py extract
python generate_report.py
python -m unittest discover -s tests -v
python desktop_app.py
```

Windows 可直接运行交付的 exe。源码包附 `build_windows.ps1`，可使用 `requirements-build.txt` 构建。exe 通过自身内置数据运行；离线自检和窗口测试结果随交付提供。联网采集测试状态见 `data/processed/crawler_live_check.json`，执行时网络和来源可用性会影响结果。
"""
    (ROOT / "实验报告.md").write_text(content, encoding="utf-8")
    print("已生成实验报告、对比图与逐条预测 CSV。")


if __name__ == "__main__":
    main()
