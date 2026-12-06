"""第 14 周改进方案：别名精确匹配、字符向量召回与上下文证据消歧。"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any

from src.aligner_baseline import tfidf_similarity
from src.common import normalize_text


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
    return " ".join([entity.get("standard_name", ""), entity.get("security_code", ""),
                     entity.get("industry", ""), entity.get("business_segment", ""),
                     entity.get("registered_region") or "", *entity.get("aliases", []),
                     *entity.get("historical_names", [])])


def align(mention: str, context: str, kb: dict[str, Any], top_k: int = 5,
          minimum_score: float = 0.38, use_llm: bool = False) -> dict[str, Any]:
    entities = kb.get("entities", [])
    mention_norm = normalize_text(mention)
    exact = []
    for entity in entities:
        aliases = [entity.get("standard_name", ""), entity.get("security_code", ""),
                   entity.get("security_code", "").split(".")[0],
                   *entity.get("aliases", []), *entity.get("historical_names", [])]
        if mention_norm and any(mention_norm == normalize_text(alias) for alias in aliases if alias):
            exact.append(entity)
    if len(exact) == 1:
        e = exact[0]
        return {"decision": e.get("entity_id") or e.get("security_code"), "status": "aligned",
                "stage": "exact_alias", "confidence": 1.0,
                "candidates": [{"entity": e, "score": 1.0, "evidence": ["名称/代码精确命中"]}]}

    candidates = []
    context_norm = normalize_text(context)
    for entity in entities:
        name_score = max(
            candidate_similarity(mention, alias)
            for alias in [entity.get("standard_name", ""), *entity.get("aliases", []),
                          *entity.get("historical_names", [])] if alias
        ) if entity.get("standard_name") or entity.get("aliases") else 0.0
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
