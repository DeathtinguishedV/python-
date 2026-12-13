# 待复核记录的本地辅助排序实验

对于规则无法唯一判定的企业，模型能否给复核者提供正确的首选候选？程序把模型建议单独写入实验报告。原始记录、审核结论和页面上的正式判定都保持不变。

## 先检查样本

在项目根目录用 Python 3.12 运行。默认只检查六家参考库的逐条评测，不需要模型或密钥。

```bash
python -m src.experiments --output experiment.json
```

按[双人盲审流程](../benchmark/REVIEW_WORKFLOW.md)准备共识表。四类样本各至少 10 条独立核验通过后才能运行辅助模型。未达到条件时，`official.ready` 为 `false`，`ranking` 为 `null`，模型不会加载。不要把候选预填答案当作人工核验结果。

## 使用本地模型

以下命令使用同一份共识表生成三个独立报告。模型目录和文件为示例路径。请在本地提供可信权重，句向量依赖 `sentence-transformers`，GGUF 对话模型依赖 `llama-cpp-python`。两个选项互斥，程序不下载权重或调用网络 API。

```bash
python -m src.experiments --input reviews/consensus.csv --output reviews/rules.json
python -m src.experiments --input reviews/consensus.csv --embedding-dir models/encoder --output reviews/vectors.json
python -m src.experiments --input reviews/consensus.csv --llm-file models/chat.gguf --output reviews/llm.json
```

只有已双审、规则输出待复核、有候选且没有标识冲突的记录进入实验。模型输入仅含提及、上下文、地区以及候选的名称、别名和区分词。人工标签与备注留在评分环节。

- 句向量对归一化后的向量计算余弦相似度。最高分并列、非正或分数无效时弃权。
- 本地对话模型以零温度返回候选内部 ID 或 `NIL`。缺失、空值、无效格式、名单外 ID 均按弃权处理。
- 模型加载或推理失败会终止运行，保留原报告。未启用模型时，`ranking` 为 `null`。

## 解读报告

`official` 与逐条评测口径一致。仅在相同的输入 SHA-256 和参考库版本下比较 `ranking`。

| 字段 | 含义 |
|---|---|
| `hits` | 建议 ID 与人工确认的法人一致 |
| `wrong` | ID 错误，或人工要求待复核、未匹配时仍给出了建议 |
| `abstained` | 参加辅助排序但未给出有效建议 |
| `calls` | 进入实验的记录数，等于前三项之和 |
| `elapsed_seconds` | 复核实验耗时，含首次模型加载，不含正式评测 |
| `encoded_texts`、`total_tokens` | 编码文本数与模型报告的用量。用量不适用或缺失时为 `null` |

`cases` 可逐条核对候选、建议、来源与人工反馈。输入自带的 `published_at` 和 `reviewed_at` 可用于追溯时间。报告记录运行时间和模型名称，复现时一并保留输入、代码版本、模型文件及依赖版本。报告可能含复核者标识和备注，请在本地保管。
