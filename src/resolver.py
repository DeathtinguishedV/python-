"""Offline resolution of one enterprise mention to a stable reference ID."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from src.aligner_baseline import literal_similarity


MINIMUM_NAME_SCORE = 0.78
MINIMUM_NAME_GAP = 0.08
TOP_K = 5
_IDENTITY_EVIDENCE = {"stock_code", "credit_code"}

_STOCK_CODE = r"[0-9]{6}(?:\.[A-Z]{2})?"
_CREDIT_CODE = r"[0-9A-Z]{2}[0-9]{6}[0-9A-Z]{10}"


@dataclass(frozen=True)
class _NameMatch:
    entity_id: str
    value: str
    score: float


@dataclass(frozen=True)
class _Signal:
    kind: str
    field: str
    value: str
    entity_ids: set[str]


@dataclass(frozen=True)
class _Decision:
    status: str
    entity_id: str = ""
    reason: str = ""
    reason_kind: str = "decision"


def _code_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().upper()


def _name_matches(mention: str, entities: list[dict[str, Any]]) -> list[_NameMatch]:
    matches = []
    for entity in entities:
        names = [entity["standard_name"], *entity.get("aliases", []), *entity.get("historical_names", [])]
        score, value = max((literal_similarity(mention, name), name) for name in names)
        matches.append(_NameMatch(entity["entity_id"], value, score))
    return sorted(matches, key=lambda match: (-match.score, match.entity_id))


def _identifier_indexes(entities: list[dict[str, Any]]) -> dict[str, dict[str, set[str]]]:
    stocks: dict[str, set[str]] = defaultdict(set)
    credits: dict[str, set[str]] = defaultdict(set)
    for entity in entities:
        entity_id = entity["entity_id"]
        if security_code := _code_text(entity.get("security_code") or ""):
            stocks[security_code].add(entity_id)
            stocks[security_code.split(".", 1)[0]].add(entity_id)
        if credit_code := _code_text(entity.get("unified_social_credit_code") or ""):
            credits[credit_code].add(entity_id)
    return {"stock_code": stocks, "credit_code": credits}


def _subject_identifiers(
    mention: str, stock_code: str, credit_code: str, indexes: dict[str, dict[str, set[str]]],
) -> list[_Signal]:
    values = [("stock_code", "stock_code", stock_code), ("credit_code", "credit_code", credit_code)]
    stripped_mention = _code_text(mention)
    if re.fullmatch(_STOCK_CODE, stripped_mention):
        values.append(("stock_code", "mention", mention))
    elif re.fullmatch(_CREDIT_CODE, stripped_mention):
        values.append(("credit_code", "mention", mention))
    return [
        _Signal(kind, field, code, indexes[kind].get(code, set()))
        for kind, field, value in values
        if (code := _code_text(value))
    ]


def _select(
    name_matches: list[_NameMatch], eligible: set[str], signals: list[_Signal], *, use_evidence: bool,
) -> _Decision:
    if not eligible:
        return _Decision("UNMATCHED", reason="参考库中没有达到阈值的名称候选或可核验的主体标识。")

    if signals:
        exact_ids = {match.entity_id for match in name_matches if match.score == 1.0}
        supported = eligible & exact_ids if exact_ids else eligible.copy()
        for signal in signals:
            supported.intersection_update(signal.entity_ids)
        if not supported:
            return _Decision("NEEDS_REVIEW", reason="名称或主体标识冲突，需人工核验。", reason_kind="conflict")
        if len(supported) == 1:
            if not exact_ids and not any(signal.kind in _IDENTITY_EVIDENCE for signal in signals):
                return _Decision("NEEDS_REVIEW", reason="仅有相似名称与辅助线索，仍需确认法人身份。")
            return _Decision("ALIGNED", next(iter(supported)))
        return _Decision("NEEDS_REVIEW", reason="证据仍指向多个候选。")

    top = name_matches[0]
    if len(name_matches) > 1 and top.score - name_matches[1].score < MINIMUM_NAME_GAP:
        return _Decision("NEEDS_REVIEW", reason="名称候选接近，缺少可区分主体的证据。")
    if use_evidence and top.score < 1.0:
        return _Decision("NEEDS_REVIEW", reason="名称相似，仍需证据确认是否为同一法人。")
    return _Decision("ALIGNED", top.entity_id)


def resolve_mention(
    mention: str,
    kb: dict[str, Any],
    *,
    stock_code: str = "",
    credit_code: str = "",
    use_evidence: bool = True,
) -> dict[str, Any]:
    """Resolve a mention without I/O. Structured identifiers describe the subject."""
    entities = {entity["entity_id"]: entity for entity in kb.get("entities", [])}
    name_matches = _name_matches(mention, list(entities.values()))
    eligible = {match.entity_id for match in name_matches if match.score >= MINIMUM_NAME_SCORE}
    signals = []
    if use_evidence:
        indexes = _identifier_indexes(list(entities.values()))
        signals = _subject_identifiers(mention, stock_code, credit_code, indexes)
        for signal in signals:
            eligible.update(signal.entity_ids)

    decision = _select(name_matches, eligible, signals, use_evidence=use_evidence)
    entity_id = decision.entity_id
    shown = [match for match in name_matches if match.entity_id in eligible]
    if decision.status == "NEEDS_REVIEW" and not signals and len(name_matches) > 1:
        runner_up = name_matches[1]
        if runner_up.entity_id not in eligible:
            shown.append(runner_up)
    shown.sort(key=lambda match: (match.entity_id != entity_id, -match.score, match.entity_id))
    candidates = [
        {
            "entity_id": match.entity_id,
            "canonical_name": entities[match.entity_id]["standard_name"],
            "name_score": match.score,
        }
        for match in shown[:TOP_K]
    ]
    evidence = [
        {"entity_id": match.entity_id, "kind": "name", "field": "mention", "value": match.value}
        for match in shown[:TOP_K]
        if match.score >= MINIMUM_NAME_SCORE
    ]
    evidence.extend(
        {"entity_id": key, "kind": signal.kind, "field": signal.field, "value": signal.value}
        for signal in signals
        for key in sorted(signal.entity_ids)
    )
    evidence.extend(
        {"entity_id": "", "kind": "unknown_identifier", "field": signal.field, "value": signal.value}
        for signal in signals
        if not signal.entity_ids
    )
    if decision.reason:
        evidence.append({"entity_id": "", "kind": decision.reason_kind, "field": "", "value": decision.reason})
    return {
        "entity_id": entity_id,
        "canonical_name": entities[entity_id]["standard_name"] if entity_id else "",
        "status": decision.status,
        "candidates": candidates,
        "evidence": evidence,
    }
