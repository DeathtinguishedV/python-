# 人工标注说明

`alignment_test_set.json` 当前有 116 条候选样本，覆盖工作簿中 29 个配对案例和四种名称/上下文输入形式。它们是由名单自动展开的待审条目，不是已经人工核验的 benchmark；`gold_same` 为空是有意设置。

请逐条按文本对应时点标注：

- `gold_same: true`：两处提及指向同一法人主体。简称、股票代码、明确的历史名称可以和现名为正例。
- `gold_same: false`：指向不同法人。同行公司、近名公司、母公司与子公司、供应商与客户都不能仅凭业务关联合并。
- 若现有证据不足，保持 `gold_same: null`，并在 `annotation_note` 记录原因；不纳入 Precision/Recall/F1。

完成标注后，将 `annotation_status` 改为 `verified`，记录 `annotator`，并在 `annotation_note` 留下证据出处或复核说明。评测脚本只对 `gold_same` 非空的记录计分。建议金融领域标注人依据公告/登记信息复核公司名称、曾用名、代码和关系方向。
