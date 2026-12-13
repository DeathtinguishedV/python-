"""Read-only tools for an Agent orchestrator, also available over local JSON Lines."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import sys

from src.common import load_course_kb
from src.knowledge import load_full_kb, lookup_id
from src.mention_batch import EVIDENCE_COLUMNS, read_json_line, resolve_row


def _tool(name, description, required, optional=()):
    return {"name": name, "description": description, "parameters": {
        "type": "object", "required": [required], "additionalProperties": False,
        "properties": {key: {"type": "string"} for key in (required, *optional)},
    }}


TOOLS = {
    "resolve_entity": _tool("resolve_entity", "按原文解析一家企业，代码字段只填该企业的标识。"
                            "仅在 ALIGNED 时使用返回的法人 ID。", "mention",
                            (*EVIDENCE_COLUMNS, "source_doc", "mention_id", "published_at")),
    "lookup_entity": _tool("lookup_entity", "根据内部 ID、带市场的证券代码或信用代码查询法人和来源。",
                           "identifier"),
}


def call_tool(name: str, arguments: dict, kb: dict) -> dict:
    """Use one caller-supplied snapshot for all steps of a task. No hidden history."""
    if not isinstance(name, str) or name not in TOOLS or not isinstance(arguments, dict):
        raise ValueError("需要有效的工具名和参数对象")
    schema = TOOLS[name]["parameters"]
    if arguments.keys() - schema["properties"].keys() or not all(isinstance(x, str) for x in arguments.values()):
        raise ValueError("请按工具定义提供字符串参数，不能传入预设判定")
    for value in arguments.values():
        value.encode("utf-8")
    required = schema["required"][0]
    if not arguments.get(required, "").strip():
        raise ValueError(f"缺少 {required}")
    if name == "lookup_entity":
        key = lookup_id(kb, arguments["identifier"])
        entity = next((e for e in kb["entities"] if e["entity_id"] == key), None)
        return {"snapshot_version": kb["snapshot_version"], "entity": deepcopy(entity)}
    result = resolve_row(arguments, kb)
    conflict = any(e["kind"] in ("conflict", "unknown_identifier") for e in result["evidence"])
    actions = {
        "ALIGNED": "use_entity",
        "NEEDS_REVIEW": "human_review" if conflict else "request_context",
        "UNMATCHED": "search_reference",
    }
    return {**result, "next_action": actions[result["status"]],
            **{k: arguments[k] for k in ("source_doc", "mention_id", "published_at") if k in arguments}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", choices=["course", "full"], default="full")
    parser.add_argument("--schema", action="store_true", help="列出可注册的工具")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.schema:
        print(json.dumps(list(TOOLS.values()), ensure_ascii=False, indent=2))
        return
    kb = load_course_kb() if args.snapshot == "course" else load_full_kb()
    # 按行解码，避免一行损坏的字节导致后续请求被丢弃。
    for index, line in enumerate(sys.stdin.buffer, 1):
        try:
            text = line.decode("utf-8-sig" if index == 1 else "utf-8")
            request = read_json_line(text, index)
            if not isinstance(request, dict):
                raise ValueError("每行请输入一个 JSON 对象")
            result = call_tool(request.get("name"), request.get("arguments"), kb)
        except UnicodeError:
            result = {"error": "请使用 UTF-8 编码和完整的 Unicode 字符"}
        except (ValueError, RecursionError) as exc:
            result = {"error": str(exc)}
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
