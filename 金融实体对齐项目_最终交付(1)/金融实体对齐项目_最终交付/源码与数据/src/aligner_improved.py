"""第 14 周改进方案：别名精确匹配、字符向量召回与上下文证据消歧。"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from functools import lru_cache
from typing import Any

from src.aligner_baseline import tfidf_similarity
from src.common import normalize_text

_COUNTERPARTY_CUES = (
    "供应商", "客户", "关联方", "交易对方", "对手方", "被担保人", "担保人",
    "债权人", "债务人", "子公司", "母公司", "联营企业", "合营企业", "合作方",
    "采购方", "销售方", "披露方",
)
_TICKER = re.compile(r"(?<![A-Z0-9_.])\d{6}(?:\.[A-Z]{2})?(?![A-Z0-9_]|\.[A-Z0-9_])")
_CREDIT_CODE = re.compile(r"(?<![0-9A-Z])[0-9A-Z]{18}(?![0-9A-Z])")
_REGION_VENUE_SUFFIXES = frozenset("路街道巷号场园厂店桥湖山河江广场馆站港岛大公学院")
_REGION_CUES = ("位于", "位於", "坐落", "座落", "地处", "地處", "地址", "住所", "注册地", "註冊地")


def _stable_id(entity: dict[str, Any]) -> str | None:
    return entity.get("entity_id") or entity.get("security_code")


def _is_counterparty_position(text: str, start: int) -> bool:
    prefix = text[max(0, start - 24):start]
    return any(cue in prefix for cue in _COUNTERPARTY_CUES)


def _identity_context_signals(
    mention: str, context: str, entities: list[dict[str, Any]],
) -> list[set[str]]:
    """Return independent subject signals, excluding evidence attached to counterparties."""
    text = unicodedata.normalize("NFKC", context).casefold()
    mention_text = unicodedata.normalize("NFKC", mention).casefold()
    mention_spans = [m.span() for m in re.finditer(re.escape(mention_text), text)] if mention_text else []
    signals: list[set[str]] = []

    names: dict[str, set[str]] = {}
    for entity in entities:
        entity_id = _stable_id(entity)
        if entity_id and entity.get("standard_name"):
            name = unicodedata.normalize("NFKC", entity["standard_name"]).casefold()
            names.setdefault(name, set()).add(entity_id)
    accepted_spans: list[tuple[int, int]] = []
    for name in sorted(names, key=lambda item: (-len(item), item)):
        occurrences = [
            match.span() for match in re.finditer(re.escape(name), text)
            if not _is_counterparty_position(text, match.start())
            and not any(start <= match.start() and match.end() <= end for start, end in mention_spans)
            and not any(start <= match.start() and match.end() <= end for start, end in accepted_spans)
        ]
        if occurrences:
            accepted_spans.extend(occurrences)
            signals.append(names[name])

    tickers: dict[str, set[str]] = {}
    credits: dict[str, set[str]] = {}
    for entity in entities:
        entity_id = _stable_id(entity)
        if not entity_id:
            continue
        code = unicodedata.normalize("NFKC", entity.get("security_code") or "").upper()
        if code:
            tickers.setdefault(code, set()).add(entity_id)
            if "." in code:
                tickers.setdefault(code.split(".", 1)[0], set()).add(entity_id)
        credit = unicodedata.normalize(
            "NFKC", entity.get("entity_id") or entity.get("unified_social_credit_code") or ""
        ).upper()
        if len(credit) == 18:
            credits.setdefault(credit, set()).add(entity_id)

    ticker_label = re.compile(r"(?:证券|股票|證券)(?:代码|代碼|代号|代號)\s*(?:为|為|是)?\s*[:：]?\s*", re.I)
    for match in _TICKER.finditer(text.upper()):
        if _is_counterparty_position(text, match.start()):
            continue
        code = match.group()
        prefix = text[max(0, match.start() - 16):match.start()]
        labeled = bool(ticker_label.search(prefix))
        if "." not in code and not labeled:
            continue
        signals.append(tickers.get(code, set()))
    for match in _CREDIT_CODE.finditer(text.upper()):
        if _is_counterparty_position(text, match.start()):
            continue
        signals.append(credits.get(match.group(), set()))

    venue_chars = frozenset("路街道巷号場场园厂店桥橋湖山河江广場广场馆館站港岛島大公学院學院")
    for entity in entities:
        entity_id = _stable_id(entity)
        if not entity_id:
            continue
        terms = [entity.get("registered_region") or ""]
        terms.extend(entity.get("evidence_terms", {}).get("region", []))
        for raw_term in terms:
            term = unicodedata.normalize("NFKC", str(raw_term)).casefold().strip()
            if len(term) < 2:
                continue
            for match in re.finditer(re.escape(term), text):
                if _is_counterparty_position(text, match.start()):
                    continue
                before = text[max(0, match.start() - 8):match.start()]
                after = text[match.end():match.end() + 1]
                if any(negation in before for negation in ("不在", "并非", "不是", "非在")):
                    continue
                if after in venue_chars:
                    continue
                if len(term) >= 3 or after in "市区县镇省鄉乡" or any(before.endswith(cue) for cue in (*_REGION_CUES, "在")):
                    signals.append({entity_id})
                    break
    return signals


def _review_result(candidates: list[dict[str, Any]], reason: str) -> dict[str, Any]:
    return {"decision": "NIL", "status": "needs_review", "stage": "context_disambiguation",
            "confidence": max((item["score"] for item in candidates), default=0.0),
            "candidates": candidates, "reason": reason}


@lru_cache(maxsize=1)
def _embedding_model(model_name: str) -> Any:
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(model_name)


@lru_cache(maxsize=2048)
def _similarity_cached(left: str, right: str) -> float:
    model_name = os.getenv("FIN_ENTITY_EMBEDDING_MODEL", "").strip()
    if model_name:
        try:
            from sentence_transformers import util
            model = _embedding_model(model_name)
            vectors = model.encode([left, right], normalize_embeddings=True)
            return float(util.cos_sim(vectors[0], vectors[1]).item())
        except (ImportError, OSError, RuntimeError, ValueError):
            pass
    return tfidf_similarity(left, right)


def candidate_similarity(left: str, right: str) -> float:
    """优先采用配置的中文句向量，未配置或模型不可用时回落到字符 TF-IDF。"""
    return _similarity_cached(left, right)


def _llm_rerank(mention: str, context: str, candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key, base_url=os.getenv("OPENAI_BASE_URL") or None)
        compact = [{
            "standard_name": item["entity"].get("standard_name"),
            "entity_id": item["entity"].get("entity_id"),
            "security_code": item["entity"].get("security_code"),
            "industry": item["entity"].get("industry"),
            "business_segment": item["entity"].get("business_segment"),
            "registered_region": item["entity"].get("registered_region"),
            "retrieval_score": round(item["score"], 4),
            "evidence": item["evidence"],
        } for item in candidates]
        response = client.chat.completions.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "你负责中文金融实体消歧。只可从候选标准主体中选择，或返回 NIL。名称相似不等于同一法人；依据上下文、行业、业务、地域及证券代码证据判断。输出 JSON：security_code、decision（候选证券代码或 NIL）、reason。"},
                {"role": "user", "content": json.dumps({"mention": mention, "context": context, "candidates": compact}, ensure_ascii=False)},
            ],
        )
        result = json.loads(response.choices[0].message.content or "{}")
        allowed = {item["entity"].get("security_code") for item in candidates}
        if result.get("decision") != "NIL" and result.get("decision") not in allowed:
            return None
        return result
    except Exception:
        return None


def _text(entity: dict[str, Any]) -> str:
    return " ".join([entity.get("standard_name", ""), entity.get("security_code") or "",
                     entity.get("industry", ""), entity.get("business_segment", ""),
                     entity.get("registered_region") or "", *entity.get("aliases", []),
                     *entity.get("historical_names", [])])


def align(mention: str, context: str, kb: dict[str, Any], top_k: int = 5,
          minimum_score: float = 0.38, use_llm: bool = False) -> dict[str, Any]:
    entities = kb.get("entities", [])
    mention_norm = normalize_text(mention)
    exact = []
    for entity in entities:
        aliases = [entity.get("standard_name", ""), entity.get("entity_id") or "",
                   entity.get("security_code") or "",
                   (entity.get("security_code") or "").split(".")[0],
                   *entity.get("aliases", []), *entity.get("historical_names", [])]
        # 去除法人组织后缀；共享简称必须保留多个候选，不能按列表顺序取首个。
        aliases.append(re.sub(r"(?:股份有限公司|股份公司|有限公司)$", "", entity.get("standard_name", "")))
        if mention_norm and any(mention_norm == normalize_text(alias) for alias in aliases if alias):
            exact.append(entity)
    identity_signals = _identity_context_signals(mention, context, entities)
    if len(exact) == 1:
        e = exact[0]
        entity_id = _stable_id(e)
        if any(not signal or entity_id not in signal for signal in identity_signals):
            return _review_result(
                [{"entity": e, "score": 1.0, "evidence": ["名称精确命中，但上下文身份线索冲突或无法核验"]}],
                "名称与上下文中的企业身份线索冲突，保留人工复核。",
            )
        return {"decision": e.get("entity_id") or e.get("security_code"), "status": "aligned",
                "stage": "exact_alias", "confidence": 1.0,
                "candidates": [{"entity": e, "score": 1.0, "evidence": ["名称/代码精确命中"]}]}

    if len(exact) > 1:
        exact_ids = {_stable_id(entity) for entity in exact}
        supported = set(exact_ids)
        for signal in identity_signals:
            supported.intersection_update(signal)
        candidate_rows = [
            {"entity": entity, "score": 1.0,
             "evidence": ["名称精确命中", "上下文身份线索命中" if _stable_id(entity) in supported else "共享简称存在歧义"]}
            for entity in exact
        ]
        if len(supported) == 1:
            selected = next(entity for entity in exact if _stable_id(entity) in supported)
            return {"decision": _stable_id(selected), "status": "aligned",
                    "stage": "context_disambiguation", "confidence": 1.0,
                    "candidates": candidate_rows}
        return _review_result(candidate_rows, "共享简称没有唯一且一致的企业身份线索，保留人工复核。")

    candidates = []
    context_norm = normalize_text(context)
    for entity in (exact if exact else entities):
        name_score = max(
            candidate_similarity(mention, alias)
            for alias in [entity.get("standard_name", ""), *entity.get("aliases", []),
                          *entity.get("historical_names", [])] if alias
        ) if entity.get("standard_name") or entity.get("aliases") else 0.0
        if exact:
            name_score = 1.0
        evidence: list[str] = []
        score = 0.72 * name_score
        industry = entity.get("industry", "")
        segment = entity.get("business_segment", "")
        if industry and normalize_text(industry) in context_norm:
            score += 0.10
            evidence.append(f"行业上下文命中：{industry}")
        if segment and normalize_text(segment) in context_norm:
            score += 0.08
            evidence.append(f"业务环节命中：{segment}")
        region = entity.get("registered_region") or ""
        if region and normalize_text(region) in context_norm:
            score += 0.10
            evidence.append(f"地域上下文命中：{region}")
        for alias in entity.get("aliases", []):
            if alias and normalize_text(alias) in context_norm:
                evidence.append(f"参考别名出现：{alias}")
        candidates.append({"entity": entity, "score": min(score, 0.99), "name_score": name_score,
                           "evidence": evidence or ["名称字符向量相似度"]})
    candidates.sort(key=lambda x: x["score"], reverse=True)
    top = candidates[:top_k]
    if not top or top[0]["score"] < minimum_score:
        return {"decision": "NIL", "status": "nil", "stage": "candidate_recall",
                "confidence": 0.0, "candidates": top}
    if not exact:
        return _review_result(top, "仅有模糊名称相似度，缺少可核验的主体身份线索。")
    if use_llm:
        reranked = _llm_rerank(mention, context, top)
        if reranked:
            selected = next((item for item in top
                             if item["entity"].get("security_code") == reranked.get("decision")), None)
            if selected is None:
                return {"decision": "NIL", "status": "nil", "stage": "evidence_llm_rerank",
                        "confidence": 0.0, "candidates": top, "reason": reranked.get("reason", "")}
            return {"decision": selected["entity"].get("entity_id") or selected["entity"].get("security_code"),
                    "status": "aligned", "stage": "evidence_llm_rerank",
                    "confidence": selected["score"], "candidates": top,
                    "reason": reranked.get("reason", "")}
    gap = top[0]["score"] - (top[1]["score"] if len(top) > 1 else 0)
    if len(top) > 1 and gap < 0.08:
        return {"decision": "NIL", "status": "needs_review", "stage": "context_disambiguation",
                "confidence": top[0]["score"], "candidates": top,
                "reason": "前两名候选分差不足，保留 NIL/人工复核以减少误合并"}
    best = top[0]["entity"]
    return {"decision": best.get("entity_id") or best.get("security_code"),
            "status": "aligned", "stage": "context_disambiguation",
            "confidence": top[0]["score"], "candidates": top}
