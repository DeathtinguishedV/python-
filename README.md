# 中文企业跨文档实体对齐与消歧

一张表里出现“通富微电”和“通富微电子股份有限公司”，如何识别同一家企业？两个“三环集团”又为何分别指向潮州和武汉？程序按名称、主体代码和上下文匹配参考库，保留每一行及判断依据。缺少证据或证据冲突的记录交给人工。

**第一次试用请看[三分钟指南](docs/试用指南.md)。** 演示小组先在自己的电脑启动网页，其他同学在浏览器中操作。页面默认使用固定的六家课程库，全程不调用在线模型。

## 启动网页

使用 Python 3.12。命令行批量对齐、原文提及解析、Agent 工具和逐条评测只需要标准库。演示网页只需安装 Streamlit。

```bash
python -m pip install "streamlit>=1.56,<2"
python -m streamlit run app.py --server.address 127.0.0.1
```

本机访问 [http://127.0.0.1:8501](http://127.0.0.1:8501)。若需多人使用，可由演示组在受信任的局域网将监听地址改为演示电脑的局域网 IP，让同学在浏览器访问相同 IP 和端口。网页没有登录机制，避免直接暴露到公网。各会话独立，**重新开始**会清空当前试用结果。

1. 选 **立即体验示例**，检查 4 条已对齐、2 条待复核、1 条未匹配。按法人分组可以看到来自两份文档的通富微电归到同一 ID。
2. 选 **查看两份真实公告的对齐结果**，按原文位置复查证据。用 `python demo/generate_announcements.py` 可从仓库归档重现样例。
3. 下载 [CSV 模板](demo/template.csv) 或 [JSON 模板](demo/template.json)，修改后上传。预览后开始对齐，筛选不影响下载的记录范围。

## 文件约定

输入为带表头的 CSV 或 JSON 对象数组，使用 UTF-8，可带 BOM。每行代表一处提及。必填 `mention_id`（唯一记录编号）、`source_doc`（来源文档标识或 URL）、`mention`（名称、简称或代码）。可选 `context`、`stock_code`、`credit_code`、`region`。这些字段都用字符串，缺少可选证据可省略或填空字符串。主体代码不要填交易对手的代码。保留其他字段和输入顺序。

| 追加字段 | 说明 |
|---|---|
| `entity_id`、`canonical_name` | 稳定内部 ID 和标准法人名称，只有已对齐记录填写 |
| `status` | `ALIGNED` 已对齐、`NEEDS_REVIEW` 待复核、`UNMATCHED` 未匹配 |
| `candidates`、`evidence` | 候选与依据，JSON 使用数组，CSV 使用数组的 JSON 文本 |

网页按输入格式下载，CLI 按输出扩展名选择格式。保留 JSON 额外字段的原生类型请导出 JSON。高精度金额和前导零代码请用字符串。CSV 输出带 BOM，网页和桌面版自动转义可能成为公式的值，CLI 默认保留原值，给表格软件使用时加 `--spreadsheet-safe`。整份校验通过后才原子写入。

## 离线运行

```bash
python main.py align-batch --input demo/mentions.csv --output aligned.csv --spreadsheet-safe
python main.py align-batch --input demo/template.json --output aligned.json
python main.py align-batch --snapshot full --input demo/mentions.csv --output expanded.json
python main.py align-documents --input data/raw/collection/financial_text_20261205_191701.jsonl --output documents.json
python main.py evaluate-mentions --output mention-evaluation.json
python main.py evaluate --output pair-evaluation.json
python -m unittest discover -s tests
```

- **参考范围**。网页与 `align-batch` 默认 `course`（6 家）。`align-documents`、桌面单条比较及 Agent 默认 `full`（51 家）。桌面批处理可选择课程库。切换完整库后 D06 北方华创已在库内，七条示例的结果会变化。
- **原文处理**。JSONL 每行一个对象，提供 `content`、`clean_text` 或 `title`，建议加 `source_doc`、`url` 或 `doc_id`。按库中名称及证券代码抽取，不保证识别未收录的新企业。按非空记录从 1 起的 `source_row` 找回文档，再使用原文 `source_field` 的 `[start,end)` 字符区间定位。空结果不会清空已有导出。
- **评测**。40 条逐条候选尚待双审。用[盲审工具](benchmark/REVIEW_WORKFLOW.md)生成两份独立表后合并，网页“评测”可载入共识表。成对评测默认读取 116 条历史核验记录。去重后 85 条有效负例，2 条待定。该数据只能衡量负例误合并和覆盖情况，无法衡量同一法人召回率。详见[标注说明](benchmark/ANNOTATION_GUIDE.md)。
- **原有入口**。`align --mention "通富微电"` 保留旧 `decision` 字段，跨文档关联统一使用 `entity_id`。`extract` 对归档去重并抽取。`collect` 使用名单工作簿和公开来源，安装 `requirements.txt` 后再运行。历史来源说明见[采集流程](金融文本采集与实体特征说明.md)。
- **工具与实验**。[Agent 接入和 JSONL 调用](docs/agent.md)支持查询与补充证据。[本地排序实验](docs/experiments.md)需独立核验和本地模型。实验建议不会回写正式判定。

## Windows 桌面版

Windows 下运行 `python -m pip install -r requirements-build.txt`，然后 `python build_windows.py`。也可在安装依赖后直接运行 `python desktop_app.py`。打包程序在 `dist/金融实体对齐系统.exe`。支持 `--self-test` 和 `--smoke-gui`。独立数据目录及迁移说明见[维护与验收](docs/维护与验收.md)。

## 开发入口

根目录是唯一维护的实现。原“最终交付”子目录作为历史快照保留，不参与构建。根目录 `data/processed/` 中随仓库保留的旧产物不代表新版结果。请用上面的命令重新生成独立报告。网页、命令行、桌面端和 Agent 共用 `src.resolver.resolve_mention`。

## 试用包

在干净的项目目录运行 `python tools/package_trial.py` 生成网页试用包。验证 Windows 构建后，可运行 `python tools/package_trial.py --with-exe` 生成含免安装程序、源码、模板及指南的课堂试用包。产物在 `dist/`，请先完整解压。打包前请确认参考库、归档及评测文件使用的是可公开的课程数据。
