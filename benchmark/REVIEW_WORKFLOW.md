# 逐条提及的双人盲审

以下命令在仓库根目录运行，仅使用 Python 标准库。负责人保管原始候选表和两份回收表，复核者各自只拿到一份空白表、[六家课程参考库](../data/course_reference_kb.json)和本说明。

## 1. 分发前准备

把命令中的两个占位标识替换为两名组员各自的编号。请使用文本编号，避免 Excel 自动转成数字。

```bash
python tools/review_mentions.py prepare --reviewers 组员甲 组员乙 --out-dir reviews
```

`reviewer_1.csv` 和 `reviewer_2.csv` 各有 40 条。每人的顺序和编号不同，表中没有原始预填答案、场景和标注提示。编号绑定复核人、原始提及、来源和课程快照内容。若更换参考库或修订输入，请在新目录重新分发。

## 2. 各自填写

以 UTF-8 CSV 导入，所有列按文本读取，防止证券代码丢失前导零。保留全部行，只改最后四列。

| 列名 | 填写方法 |
| --- | --- |
| `scenario` | 从下表选择一个场景 |
| `expected_entity_id` | 能唯一确定主体时填课程库中的内部 ID，其他情况留空 |
| `source_location` | 写出公告页码、段落或表格位置。若有 `extra_source`，一并核对并记录 |
| `reason` | 说明本行哪些证据支持判断，或解释冲突和不确定之处 |

| 场景 | 判断 | 程序生成的状态 |
| --- | --- | --- |
| `same_entity` | 不同文档中的全称、简称、曾用名指向同一法人 | `ALIGNED` |
| `disambiguation` | 近名或同名企业可用本行证据唯一确定 | `ALIGNED` |
| `needs_review` | 存在合理候选，但证据不足或冲突 | `NEEDS_REVIEW` |
| `out_of_kb` | 已查实该主体未收录在六家快照中 | `UNMATCHED` |

原文用来查证来源。受控删减或拼接的样本只按本行的名称、上下文和结构化字段判定，不将原文中已删去的线索补回。无法完成核验时，最后四列全部留空。先独立提交，再讨论分歧。

## 3. 合并与评测

```bash
python tools/review_mentions.py merge --first reviews/reviewer_1.csv --second reviews/reviewer_2.csv --output reviews/consensus.csv
python main.py evaluate-mentions --input reviews/consensus.csv --output reviews/metrics.json
```

合并工具只创建新文件，拒绝覆盖已有表格。两人都提供定位和依据、场景与实体 ID 一致时，结果记为 `verified`。单方未填或结论不同的记录保持 `pending`。讨论后请各自另存修订表，再合并到新的文件名。工具能检查编号、输入、复核人标识和格式，人员身份与证据真实性由小组负责人核实。

四类各有至少 10 条双人共识后才给出正式分数。保留两份原始提交和共识文件供复查，避免将复核人的个人信息提交到公开仓库。

## 4. 扩展到 51 家库

运行 `python tools/review_mentions.py check-full` 查看原库外样本中哪些名称已在完整库中命中。当前 E31–E40 全部需要替换。另建完整库评测集，保留六家版原表。为替换项选择至少 10 个有真实披露和明确出处的库外输入，排除完整库中的全称、别名、历史名和身份标识后，按新快照重新核验。此命令只检查名称重合，不生成新标注。
