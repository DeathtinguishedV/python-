# 中文金融实体对齐与消歧系统

课程项目实现：从公开金融文本和企业名单构建参考知识库，抽取待对齐实体及上下文，并比较字面基线与证据增强方案。输入名单目前覆盖半导体、电子元件及 29 组近名干扰配对。

## 当前数据状态

- `data/raw/` 保存输入工作簿和原始采集记录；`data/processed/` 保存清洗与实体抽取结果。
- `data/reference_kb.json` 是标准化参考实体库，包含证券代码、公开来源核验的统一社会信用代码及来源信息。当前名单共 51 个实体，其中 48 个有中国统一社会信用代码，3 个境外注册主体标记为不适用。
- `data/social_credit_code_sources.csv` 汇总统一社会信用代码、核验状态、来源标题、公开来源链接及核验日期（2026-12-06）。境外注册主体保留披露来源和不适用说明，不以境内子公司代码替代。
- `benchmark/alignment_test_set.json` 是 116 条待人工审核的候选样本池，覆盖 29 组名单配对；`gold_same` 均为空。系统不会把未经人工核验的推测标签包装成评测结果。标注定义见 `benchmark/ANNOTATION_GUIDE.md`。
- 新闻源是公开 RSS 标题/摘要；公告记录包含 PDF 原文链接，支持文本型 PDF 提取。扫描件保留链接并标记无文本状态。

## 安装与复现

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py collect --workbook "C:\路径\企业实体对齐名单筛选.xlsx" --days 365 --per-entity 30
python main.py extract
python main.py evaluate
streamlit run app.py
```

如果已有 `data/raw/collection/*.jsonl`，可用 `python main.py collect --workbook "名单.xlsx" --skip-collection` 仅重建知识库。评测集需在人工标注 `gold_same`（true/false）后再解释 Precision、Recall 和 F1。LLM 基线为可选项，设置 `OPENAI_API_KEY`，并可用 `OPENAI_BASE_URL`、`OPENAI_MODEL` 指定兼容服务。

## 模块

| 路径 | 职责 |
| --- | --- |
| `src/data_collector.py` | 名单解析、采集调用、外部参考知识库构建 |
| `src/entity_extractor.py` | 名称/代码匹配、上下文窗口及业务特征抽取 |
| `src/aligner_baseline.py` | 字符序列相似度、TF-IDF 和可选纯 LLM 基线 |
| `src/aligner_improved.py` | 别名精确归一化、向量候选召回、上下文证据排序、可选证据 LLM 精排与 NIL |
| `src/evaluator.py` | 人工标签评测、错误案例输出 |
| `app.py` | Streamlit 交互演示 |
| `main.py` | 统一运行入口 |

## 统一社会信用代码

名单中记录中有 48 个实体已填入统一社会信用代码，并保留公开披露来源链接及核验日期。华虹宏力半导体有限公司、华润微电子有限公司和中芯国际集成电路制造有限公司为境外注册主体，不适用中国统一社会信用代码；详情见 `data/social_credit_code_sources.csv`。

## CLI 示例

```powershell
python main.py align --mention "通富微电" --context "002156 通富微电子股份有限公司从事半导体封装测试"
python -m src.entity_extractor --input data/raw/collection/financial_text.jsonl
python -m src.evaluator
```

脚本使用项目相对路径保存结果。候选召回默认使用字符级 TF-IDF；若已安装 `sentence-transformers`，可设置 `FIN_ENTITY_EMBEDDING_MODEL` 指向轻量中文/多语句向量模型启用语义向量。LLM 精排只在界面显式勾选后运行。默认公开来源和速率限制以 `financial_text_pipeline.py` 为准。参考库、别名和关系应结合公告日期核验；规则特征用于候选排序和人工审核，不替代法律主体判断。
