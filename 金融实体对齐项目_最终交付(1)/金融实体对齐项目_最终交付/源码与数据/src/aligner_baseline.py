"""第 13 周基线：字面相似度与可选纯 LLM 判别。"""
from __future__ import annotations

import os
from difflib import SequenceMatcher
from typing import Any

from src.common import normalize_text


def literal_similarity(left: str, right: str) -> float:
    a, b = normalize_text(left), normalize_text(right)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def tfidf_similarity(left: str, right: str) -> float:
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        matrix = TfidfVectorizer(analyzer="char", ngram_range=(2, 4)).fit_transform([left, right])
        return float(cosine_similarity(matrix[0], matrix[1])[0, 0])
    except (ImportError, ValueError):
        return literal_similarity(left, right)


def literal_decision(left: str, right: str, threshold: float = 0.78) -> dict[str, Any]:
    score = literal_similarity(left, right)
    return {"decision": score >= threshold, "score": score, "method": "levenshtein_like_sequence_ratio"}


def llm_decision(left: str, right: str, context: str = "", model: str | None = None) -> dict[str, Any]:
    """调用 OpenAI 兼容接口；未设置密钥时返回可解释的未运行状态。"""
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return {"decision": None, "reason": "未设置 OPENAI_API_KEY", "method": "llm_unavailable"}
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key, base_url=os.getenv("OPENAI_BASE_URL") or None)
        response = client.chat.completions.create(
            model=model or os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "你是中文金融实体对齐判别器。只依据给定名称和上下文判断是否同一法人主体；不确定时输出NIL。输出JSON：decision取same/different/NIL，reason为简短证据。"},
                {"role": "user", "content": f"实体A：{left}\n实体B：{right}\n上下文：{context}"},
            ],
        )
        import json
        result = json.loads(response.choices[0].message.content or "{}")
        return {**result, "method": "llm_name_context"}
    except Exception as exc:
        return {"decision": None, "reason": f"LLM 调用失败：{type(exc).__name__}", "method": "llm_error"}
