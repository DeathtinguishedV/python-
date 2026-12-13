"""Offline resolution of one enterprise mention to a stable reference ID."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from src.aligner_baseline import literal_similarity
from src.common import normalize_text


MINIMUM_NAME_SCORE = 0.78
MINIMUM_NAME_GAP = 0.08
TOP_K = 5
_IDENTITY_EVIDENCE = {"stock_code", "credit_code", "context_full_name"}
_COUNTERPARTY_CUES = re.compile(
    r"(?:供应商|客户|关联方|交易对方|对手方|被担保人|担保人|债权人|债务人|"
    r"子公司|母公司|联营企业|合营企业|合作方|采购方|销售方|披露方)"
)
_LOCALITY_SUFFIXES = frozenset("市区县镇省鄉乡")
_LOCALITY_VENUE_CHARS = frozenset("路街道巷号场园厂店桥湖山河江广场馆站港岛大公学院")
_LOCALITY_CUES = ("位于", "位於", "坐落", "座落", "地处", "地處", "地址", "住所", "注册地", "註冊地", "所在地")

_STOCK_CODE = r"[0-9]{6}(?:\.[A-Z]{2})?"
_CREDIT_CODE = r"[0-9A-Z]{2}[0-9]{6}[0-9A-Z]{10}"
_CODE_START = r"(?<![A-Z0-9_.])"
_CODE_END = r"(?![A-Z0-9_]|\.[A-Z0-9_])"
_LABEL_SEPARATOR = r"\s*(?:为|為|是)?\s*[:：]?\s*"
_CONTEXT_STOCK_CODE = re.compile(
    rf"(?:证券|證券|股票)(?:代码|代碼|代号|代號){_LABEL_SEPARATOR}"
    rf"(?P<labeled>{_STOCK_CODE}){_CODE_END}"
    rf"|{_CODE_START}(?P<unlabeled>[0-9]{{6}}\.[A-Z]{{2}}){_CODE_END}"
)
_CONTEXT_CREDIT_CODE = re.compile(
    rf"(?:统一社会信用代码|統一社會信用代碼){_LABEL_SEPARATOR}(?P<labeled>{_CREDIT_CODE}){_CODE_END}"
    rf"|{_CODE_START}(?P<unlabeled>{_CREDIT_CODE}){_CODE_END}"
)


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


def _code_occurrences(pattern: re.Pattern[str], text: str) -> list[tuple[str, bool, int]]:
    occurrences = []
    for match in pattern.finditer(text):
        if labeled := match.group("labeled"):
            occurrences.append((labeled, True, match.start()))
        else:
            occurrences.append((match.group("unlabeled"), False, match.start()))
    return occurrences


def _is_counterparty_position(text: str, start: int, window: int = 24) -> bool:
    """A value right after a counterparty cue describes another party, not the subject."""
    return _COUNTERPARTY_CUES.search(text[max(0, start - window):start]) is not None


def _is_subject_code(text: str, start: int) -> bool:
    """Only use a context code when it is not attached to another party."""
    return not _is_counterparty_position(text, start)


def _is_locality(text: str, start: int, end: int) -> bool:
    """Accept a real locality, not a street, venue, place name, or negated location."""
    term = text[start:end]
    following = text[end:end + 1]
    preceding = text[max(0, start - 6):start]
    if any(marker in preceding for marker in ("不在", "并非", "不是", "非在")):
        return False
    if following and following in _LOCALITY_VENUE_CHARS:
        return False
    if len(term) >= 3:
        return True
    if following and following in _LOCALITY_SUFFIXES:
        return True
    return preceding.endswith(_LOCALITY_CUES) or preceding.endswith("在")


def _context_identifiers(context: str, indexes: dict[str, dict[str, set[str]]]) -> list[_Signal]:
    text = _code_text(context)
    stocks = indexes["stock_code"]
    credits = indexes["credit_code"]
    stock_codes: dict[str, bool] = {}
    for code, labeled, start in _code_occurrences(_CONTEXT_STOCK_CODE, text):
        if not _is_subject_code(text, start):
            continue
        if labeled or code.split(".", 1)[0] in stocks:
            stock_codes[code] = True
    credit_codes: dict[str, bool] = {}
    for code, labeled, start in _code_occurrences(_CONTEXT_CREDIT_CODE, text):
        if not _is_subject_code(text, start):
            continue
        if labeled or code in credits:
            credit_codes[code] = True
    signals = [
        _Signal("stock_code", "context", code, stocks.get(code, set()))
        for code in stock_codes
    ]
    signals.extend(
        _Signal("credit_code", "context", code, credits.get(code, set()))
        for code in credit_codes
    )
    return signals


def _context_names(context: str, entities: list[dict[str, Any]], mention: str) -> list[_Signal]:
    names: dict[str, set[str]] = defaultdict(set)
    originals = {}
    for entity in entities:
        name = normalize_text(entity["standard_name"])
        if name:
            names[name].add(entity["entity_id"])
            originals[name] = entity["standard_name"]
    mention_norm = normalize_text(mention)
    mention_spans = [
        match.span() for match in re.finditer(re.escape(mention_norm), context)
    ] if mention_norm else []
    spans: list[tuple[int, int]] = []
    signals = []
    for name in sorted(names, key=lambda value: (-len(value), value)):
        # A name inside a longer legal name or inside the mention itself is not independent evidence.
        occurrences = [
            match.span() for match in re.finditer(re.escape(name), context)
            if not any(start <= match.start() and match.end() <= end for start, end in spans)
            and not any(start <= match.start() and match.end() <= end for start, end in mention_spans)
            and not _is_counterparty_position(context, match.start())
        ]
        if occurrences:
            spans.extend(occurrences)
            signals.append(_Signal("context_full_name", "context", originals[name], names[name]))
    return signals


def _context_terms(context: str, region: str, entities: list[dict[str, Any]]) -> list[_Signal]:
    hits: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    normalized_region = normalize_text(region)
    for entity in entities:
        terms = entity.get("evidence_terms", {})
        for kind in ("region", "business"):
            for term in terms.get(kind, []):
                normalized_term = normalize_text(term)
                if not normalized_term:
                    continue
                occurrences = [
                    match.start() for match in re.finditer(re.escape(normalized_term), context)
                    if not _is_counterparty_position(context, match.start())
                ]
                if kind == "business":
                    if occurrences:
                        hits[kind, "context", term].add(entity["entity_id"])
                    continue
                if any(_is_locality(context, start, start + len(normalized_term)) for start in occurrences):
                    hits[kind, "context", term].add(entity["entity_id"])
                if normalized_term in normalized_region:
                    hits[kind, "region", term].add(entity["entity_id"])
    return [_Signal(kind, field, term, entity_ids) for (kind, field, term), entity_ids in sorted(hits.items())]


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
            return _Decision("NEEDS_REVIEW", reason="名称、标识或上下文证据冲突，需人工核验。", reason_kind="conflict")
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
    context: str,
    kb: dict[str, Any],
    *,
    stock_code: str = "",
    credit_code: str = "",
    region: str = "",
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
        if eligible:
            plausible = [entities[entity_id] for entity_id in sorted(eligible)]
            normalized_context = normalize_text(context)
            signals.extend(_context_identifiers(context, indexes))
            signals.extend(_context_names(normalized_context, plausible, mention))
            signals.extend(_context_terms(normalized_context, region, plausible))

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
        "snapshot_version": kb.get("snapshot_version"),
        "entity_id": entity_id,
        "canonical_name": entities[entity_id]["standard_name"] if entity_id else "",
        "status": decision.status,
        "candidates": candidates,
        "evidence": evidence,
    }

def resolve_pair(left: str, right: str, context: str, kb: dict[str, Any]) -> dict[str, Any]:
    """A missing link is not evidence that two companies are different."""
    a = resolve_mention(left, context, kb)
    b = resolve_mention(right, context, kb)
    verdict = "NEEDS_REVIEW"
    if a["status"] == b["status"] == "ALIGNED":
        verdict = "SAME" if a["entity_id"] == b["entity_id"] else "DIFFERENT"
    return {"a": a, "b": b, "verdict": verdict, "snapshot_version": kb.get("snapshot_version")}
