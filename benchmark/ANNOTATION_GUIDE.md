# 人工标注说明

## 逐条提及核验

`mention_eval.csv` 的每一行对应一处企业提及。当前 40 条为待审核候选，预填的预期结果是审核线索。原文位置与构造变体说明在 `source_doc` 和 `annotation_note` 中。

两位组员分别查看来源文档、该行提供的证据及课程参考库，先独立判断，再讨论分歧。以该行可见的证据为准。若移除区分证据后只剩一个共享简称，标为 `NEEDS_REVIEW`，即使审核者从完整原文知道实际主体。预期结果分为以下四类：

- `same_entity` 表示不同来源对同一法人的称呼，逐行填 `ALIGNED` 和对应 `expected_entity_id`。
- `disambiguation` 表示名称相似或相同、证据唯一指向一个法人，填 `ALIGNED` 和对应 `expected_entity_id`。
- `needs_review` 表示有合理候选且证据不足或冲突，填 `NEEDS_REVIEW`，实体 ID 留空。
- `out_of_kb` 表示该法人未收入固定参考库，填 `UNMATCHED`，实体 ID 留空。

填写两位不同复核者的标识到 `reviewer_1` 和 `reviewer_2`，在 `annotation_note` 记录依据、文档位置和分歧处理，再把 `annotation_status` 更新为 `verified`。没有共识的条目继续标为 `pending`。以不同来源 URL 重复同一个名称和证据输入只计一条。评测前冻结参考库与对齐规则，演示与调参使用单独记录。

每类至少 10 条通过复核后，用 `python main.py evaluate-mentions --output mention-evaluation.json` 生成正式报告。报告中的覆盖率是自动链接数占全部样本的比例，链接精确率是正确链接数占自动链接数的比例。

双人独立核验、合并共识及扩库检查见[盲审操作说明](REVIEW_WORKFLOW.md)。使用新生成的共识表时，给评测命令增加 `--input reviews/consensus.csv`。请勿直接把候选表里的预填结果标为 verified。

## 成对样本

`evaluate` 默认读取交付版的 `alignment_test_set_verified.json`，保留原始 116 条记录的全部字段。按无序名称对和上下文去重后有 87 条。当前 85 条可计分记录全部是负例，两条独立输入仍然没有标签。报告单列两侧都成功解析的比例与待复核数。误合并率只反映不同法人被错误合并的情况，不能推断同一法人归一化能力。


`alignment_test_set.json` 当前有 116 条候选样本，覆盖工作簿中 29 个配对案例和四种名称/上下文输入形式。它们是由名单自动展开的待审条目，不是已经人工核验的 benchmark；`gold_same` 为空是有意设置。

请逐条按文本对应时点标注：

- `gold_same: true`：两处提及指向同一法人主体。简称、股票代码、明确的历史名称可以和现名为正例。
- `gold_same: false`：指向不同法人。同行公司、近名公司、母公司与子公司、供应商与客户都不能仅凭业务关联合并。
- 若现有证据不足，保持 `gold_same: null`，并在 `annotation_note` 记录原因；不纳入 Precision/Recall/F1。

完成标注后，将 `annotation_status` 改为 `verified`，记录 `annotator`，并在 `annotation_note` 留下证据出处或复核说明。评测脚本仅对状态为 `verified` 且 `gold_same` 是 JSON 布尔值的记录计分。建议金融领域标注人依据公告/登记信息复核公司名称、曾用名、代码和关系方向。
