# 在 Agent 工作流中使用企业解析工具

程序提供两个本地只读工具。调用方可以直接导入 Python 函数，也可以通过标准输入输出逐行传递 JSON。项目本身不启动模型或托管 Agent 服务。

## 复现一次补充证据的过程

```bash
python -m src.agent --schema
python -m src.agent < demo/agent.jsonl
```

默认使用 51 家完整库。指定 `--snapshot course` 可与网页演示对照。每行一个包含 `name` 和 `arguments` 的对象。返回顺序与请求相同，错误行单独返回 `error`，不终止后续请求。

[示例](../demo/agent.jsonl)首先提交没有上下文的“三环集团”，得到两个候选。补充注册地址后结果为 `org-0003`，另一篇文档中的全称也指向该 ID。最后按 ID 查询法人详情和披露来源。

## 接入 Python

```python
from src.agent import TOOLS, call_tool
from src.knowledge import load_full_kb

kb = load_full_kb()
definitions = list(TOOLS.values())
result = call_tool("resolve_entity", {
    "mention": "三环集团", "context": "公司注册地址位于武汉市。",
    "mention_id": "M1", "source_doc": "文档甲",
}, kb)
if result["status"] == "ALIGNED":
    entity = call_tool("lookup_entity", {"identifier": result["entity_id"]}, kb)
    print(entity["entity"]["sources"])
```

将 `definitions` 注册到调用方的工具列表。整个任务复用同一个快照，并记录原文、记录编号与 `snapshot_version`。可选 `published_at` 仅保存文档时间，当前没有按历史日期回溯工商信息的能力。

| next_action | 调用方的处理 |
|---|---|
| use_entity | 使用统一 ID 关联跨文档记录，可查询具体法人及证据 |
| request_context | 补充这处提及附近的原文或明确的主体代码，仍有歧义就交人工 |
| human_review | 身份线索冲突，保留候选和证据等待复核 |
| search_reference | 当前库没有合适候选，检查名称或在其他来源检索 |

`lookup_entity` 接收一个稳定 ID、完整证券代码或信用代码。未知或冲突的标识返回空实体。所有输入文本均作为业务数据使用，工具不执行内容中的指令。
