# 中文企业跨文档批量对齐与消歧

课程项目将不同文档里已经抽取的企业名称或简称链接到同一个参考库。结果保留原记录，并附上标准法人 ID、候选和判断依据。单条解析器也可供知识图谱构建流程调用。

## 离线运行

使用 Python 3.12。批量 CLI、逐条评测和解析器只需要标准库。启动界面前安装项目依赖。

```bash
python main.py align-batch --input demo/mentions.csv --output aligned.csv
python main.py evaluate-mentions --output mention-evaluation.json
python -m unittest discover -s tests
```

```bash
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

在「批量对齐」上传 CSV，或选择「内置示例」。预览对齐结果后可下载 CSV。两个入口加载同一份课程参考库，并使用同一套解析和序列化逻辑。

## CSV 合约

- 必填列为 `mention_id`、`source_doc`、`mention`。每行表示一处提及，`mention_id` 唯一，`source_doc` 可填可回查的公告链接或文档标识。
- 可选列为 `context`、`stock_code`、`credit_code`、`region`。代码以文本读取，保留 `002156` 一类前导零。结构化 ID 列表示当前提及的主体，文档中同时出现的其它代码请留在上下文里。
- 保留原列、原值和行序，追加 `entity_id`、`canonical_name`、`status`、`candidates`、`evidence`。候选和依据列是 JSON 数组。状态为 `ALIGNED`（已对齐）、`NEEDS_REVIEW`（待复核）或 `UNMATCHED`（未匹配）。后两种状态的实体 ID 和标准名称留空。
- 输入接受 UTF-8，可带 BOM。输出使用带 BOM 的 UTF-8。命令会在写入前验证整份 CSV，发现问题时返回错误和行号，保留已有结果。
- 以 `=`、`+`、`-`、`@` 开头的单元格在界面下载中会做公式转义；CLI 默认保留原值，可加 `--spreadsheet-safe` 对下载/导出结果转义。

## 演示与评测

1. **同法人归一。** 在 [演示 CSV](demo/mentions.csv) 找到通富微电的全称与简称，检查两条记录拥有相同实体 ID。
2. **共享简称分流。** 比较「三环集团」在潮州和武汉证据下的两条记录，以及无区分证据和冲突证据的待复核结果。打开依据列查看命中的字段。
3. **库外处理。** 查看库外记录的 `UNMATCHED` 状态，确认原始行仍在。
4. **对比结果。** 用 [逐条评测集](benchmark/mention_eval.csv) 比较仅用名称和使用证据的方案。评估会区别错链到另一实体和本应待复核或未匹配却被自动链接。现有 40 条候选仍待双人复核，每类达到 10 条已核验记录后才生成正式分数。 [标注指南](benchmark/ANNOTATION_GUIDE.md)

内置示例共七条，预期四条已对齐、两条待复核、一条未匹配。

课程参考库在 [course_reference_kb.json](data/course_reference_kb.json)。`entity_id` 为稳定的内部主键，证券代码和统一社会信用代码独立保存。快照附原始披露来源及核查状态，范围以演示和小评测为限。课程演示使用固定快照。旧 `collect` 将结果写入独立的 `reference_kb.json`。

名称基线和证据方案共用规范化和字面相似度。证据方案额外使用主体标识、上下文中明确出现的名称或代码，以及经来源核查的区分词。名称仅近似且证据仅为地区或业务词时，交给人工复核。`src.resolver.resolve_mention` 是不含文件操作的单条接口。正式的 LLM 精排开关实验尚未运行。

## 旧版数据与命令

旧版 `collect`、`extract`、`align`、`evaluate` 仍可运行。`collect` 使用企业名单和公开来源，写入旧版采集记录及参考库。`extract` 从 JSONL 文本抽取提及。旧版 `evaluate` 使用成对标签，和 `evaluate-mentions` 的逐条指标口径不同。现有 116 条成对候选保持待核验。

```bash
python main.py collect --workbook "data/raw/企业实体对齐名单筛选.xlsx" --skip-collection
python main.py extract
python main.py align --mention "通富微电"
python main.py evaluate
```

旧版重建由工作簿和采集文本生成，会覆盖旧版参考库中的补录字段。采集来源和处理方式见 [金融文本采集与实体特征说明](金融文本采集与实体特征说明.md)。
