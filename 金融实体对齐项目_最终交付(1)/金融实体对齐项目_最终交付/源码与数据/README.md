# 中文金融实体对齐与消歧系统

课程项目实现：从公开金融文本和企业名单构建参考知识库，抽取待对齐实体及上下文，并比较字面基线与证据增强方案。输入名单目前覆盖半导体、电子元件及 29 组近名干扰配对。

## 当前数据状态

- `data/raw/` 保存输入工作簿和原始采集记录；`data/processed/` 保存清洗与实体抽取结果。
- `data/reference_kb.json` 是标准化参考实体库，包含证券代码、公开来源核验的统一社会信用代码及来源信息。当前名单共 51 个实体，其中 49 个有中国统一社会信用代码，2 个境外注册主体标记为不适用。
- `data/social_credit_code_sources.csv` 汇总统一社会信用代码、核验状态、来源标题、公开来源链接及核验日期（2026-12-06）。境外注册主体保留披露来源和不适用说明，不以境内子公司代码替代。
- `benchmark/alignment_test_set.json` 已接入用户提供的人工核验文件，共 116 条；评测按规范化名称对和上下文去重后有 87 个独立输入，29 个重复输入只计一次。85 条负例参与计分；空标签保留，重复编号写入评测报告。原文件另存为 `alignment_test_set_verified.json`，先前未核验版本另有备份。
- 新闻源是公开 RSS 标题/摘要；公告记录包含 PDF 原文链接，支持文本型 PDF 提取。扫描件保留链接并标记无文本状态。

## 安装与复现

Windows 用户直接双击交付目录中的 `金融实体对齐系统.exe`，无需安装 Python。首次启动将内置数据释放到 exe 同级的 `项目数据/`，后续保留用户导入数据。桌面版包含对齐、人工核验评测、企业查询、公开文本采集和清洗抽取四个页面；界面操作会将结果保存到 `项目数据/data/processed/`。详细操作见 `使用说明.md`。

源码运行：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py collect --workbook "C:\路径\企业实体对齐名单筛选.xlsx" --days 365 --per-entity 30
python main.py extract
python main.py evaluate
streamlit run app.py
python desktop_app.py
```

如果已有 `data/raw/collection/*.jsonl`，可用 `python main.py collect --workbook "名单.xlsx" --skip-collection` 仅重建知识库，已核验信用代码及来源会保留。当前标注集只有负例，Recall/F1 不适用；重点报告误合并率、准确率及覆盖率。LLM 基线为源码版可选项，设置 `OPENAI_API_KEY`，并可用 `OPENAI_BASE_URL`、`OPENAI_MODEL` 指定兼容服务；默认实验未运行 LLM。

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
| `desktop_app.py` | Windows 桌面版及冻结后的数据路径处理 |
| `build_windows.ps1` | Windows 单文件 exe 构建 |
| `tests/test_project.py` | 标注边界、身份输入、同名歧义及重建保护测试 |

## 构建与检查

```powershell
pip install -r requirements.txt
pip install -r requirements-build.txt
python -m unittest discover -s tests -v
.\build_windows.ps1
.\dist\金融实体对齐系统.exe --self-test
.\dist\金融实体对齐系统.exe --smoke-gui
```

自检结果写入 exe 同级 `项目数据/exe_self_test.json`，界面测试结果写入 `项目数据/gui_smoke_test.json`。构建与实际运行环境记录见交付目录中的验证文件。

## 统一社会信用代码

名单中可适用中国统一社会信用代码的 49 个实体均已填入参考知识库，并保留公开披露来源链接及核验日期。华虹宏力半导体有限公司和华润微电子有限公司为境外注册主体，不适用中国统一社会信用代码；详情见 `data/social_credit_code_sources.csv`。

## CLI 示例

```powershell
python main.py align --mention "通富微电" --context "002156 通富微电子股份有限公司从事半导体封装测试"
python -m src.entity_extractor --input data/raw/collection/financial_text.jsonl
python -m src.evaluator
```

脚本使用项目相对路径保存结果。候选召回默认使用字符级 TF-IDF；若已安装 `sentence-transformers`，可设置 `FIN_ENTITY_EMBEDDING_MODEL` 指向轻量中文/多语句向量模型启用语义向量。LLM 精排只在界面显式勾选后运行。默认公开来源和速率限制以 `financial_text_pipeline.py` 为准。参考库、别名和关系应结合公告日期核验；规则特征用于候选排序和人工审核，不替代法律主体判断。
