"""Compatibility wrapper for the original align() and CLI decision field."""
from __future__ import annotations

from typing import Any

from src.knowledge import upgrade_kb
from src.resolver import resolve_mention


def align(mention: str, context: str, kb: dict[str, Any], top_k: int = 5,
          minimum_score: float = 0.38, use_llm: bool = False) -> dict[str, Any]:
    """Return the legacy external identifier alongside the canonical internal ID."""
    if use_llm or minimum_score != 0.38:
        raise ValueError("正式判定使用统一离线规则。可选模型请使用 python -m src.experiments。")
    if (any(not e.get("entity_id") for e in kb["entities"])
            or (kb.get("schema_version") == "1.0" and "relations" in kb)):
        kb = upgrade_kb(kb)
    result = resolve_mention(mention, context, kb)
    by_id = {row["entity_id"]: row for row in kb["entities"]}
    entity = by_id.get(result["entity_id"], {})
    decision = (entity.get("unified_social_credit_code") or entity.get("security_code")
                or result["entity_id"] or "NIL")
    statuses = {"ALIGNED": "aligned", "NEEDS_REVIEW": "needs_review", "UNMATCHED": "nil"}
    candidates = [
        {"entity": by_id[row["entity_id"]], "score": row["name_score"],
         "evidence": [e["value"] for e in result["evidence"] if e["entity_id"] == row["entity_id"]]}
        for row in result["candidates"][:max(0, top_k)]
    ]
    return {**result, "decision": decision, "status": statuses[result["status"]],
            "stage": "resolve_mention", "candidates": candidates,
            "confidence": candidates[0]["score"] if candidates and result["entity_id"] else 0.0}
