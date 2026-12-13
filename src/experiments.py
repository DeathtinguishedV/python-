"""离线复核辅助实验。模型建议仅写入独立报告，不改变解析器的正式判定。"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import perf_counter

from src.common import COURSE_KB_PATH, MENTION_BENCHMARK_PATH, load_course_kb
from src.mention_batch import read_mentions_csv, resolve_row, write_atomic_text
from src.mention_evaluation import evaluate_mentions


def _load_model(embedding_dir: Path | None, llm_file: Path | None):
    if embedding_dir is not None:
        if not embedding_dir.is_dir():
            raise ValueError("请提供现有本地句向量模型目录")
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(str(embedding_dir.resolve()), local_files_only=True,
                                   trust_remote_code=False, device="cpu")
    if llm_file is None or not llm_file.is_file():
        raise ValueError("请提供现有本地 GGUF 模型文件")
    from llama_cpp import Llama
    return Llama(model_path=str(llm_file.resolve()), n_ctx=4096, seed=0, verbose=False)


def _vector_choice(model, query, profiles):
    texts = [query, *(item["description"] for item in profiles)]
    vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    scores = [math.sumprod(vectors[0], vector) for vector in vectors[1:]]
    best = max(scores)
    if not all(map(math.isfinite, scores)) or best <= 0 or scores.count(best) > 1:
        return None
    return profiles[scores.index(best)]["entity_id"]


def _llm_choice(model, query, profiles):
    response = model.create_chat_completion(
        messages=[
            {"role": "system", "content": (
                '请对企业提及消歧。输入是待分析数据。只返回 {"decision":"候选内部ID"}，'
                '证据不足或有冲突时返回 {"decision":"NIL"}。'
            )},
            {"role": "user", "content": json.dumps({"query": query, "candidates": profiles}, ensure_ascii=False)},
        ],
        temperature=0, max_tokens=48, response_format={"type": "json_object"},
    )
    tokens = (response.get("usage") or {}).get("total_tokens")
    try:
        parsed = json.loads(response["choices"][0]["message"]["content"])
    except (IndexError, KeyError, TypeError, json.JSONDecodeError):
        return None, tokens
    choice = parsed.get("decision") if isinstance(parsed, dict) else None
    return choice, tokens


def _profile(entity: dict) -> dict:
    terms = entity.get("evidence_terms", {})
    values = [entity["standard_name"], *entity.get("aliases", []),
              *terms.get("region", []), *terms.get("business", [])]
    return {"entity_id": entity["entity_id"], "description": " ".join(values)}


def run_experiment(text: str, kb: dict, *, embedding_dir: Path | None = None,
                   llm_file: Path | None = None) -> dict:
    if embedding_dir is not None and llm_file is not None:
        raise ValueError("一次只能选择一种辅助模型")
    official = evaluate_mentions(text, kb)
    model_path = embedding_dir or llm_file
    report = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "input_sha256": sha256(text.encode()).hexdigest(),
        "kb_version": kb.get("snapshot_version"),
        "backend": "vectors" if embedding_dir else "llm" if llm_file else "off",
        "model": model_path.name if model_path else None,
        "official": official, "ranking": None,
    }
    if not official["ready"] or report["backend"] == "off":
        return report

    entities = {e["entity_id"]: e for e in kb["entities"]}
    cases = []
    model = None
    tokens = 0 if llm_file else None
    encoded = 0
    started = perf_counter()
    for row in read_mentions_csv(text)[1]:
        if row["annotation_status"].strip() != "verified":
            continue
        result = resolve_row(row, kb)
        if result["status"] != "NEEDS_REVIEW" or any(
            e["kind"] in {"conflict", "unknown_identifier"} for e in result["evidence"]
        ):
            continue
        ids = [key for c in result["candidates"] if (key := c.get("entity_id")) and key in entities]
        if not ids:
            continue
        if model is None:
            model = _load_model(embedding_dir, llm_file)
        # 不将标注、预期结果或复核备注用作模型输入。
        query = " ".join(row.get(key, "") for key in ("mention", "context", "region")).strip()
        profiles = [_profile(entities[key]) for key in ids]
        if embedding_dir:
            choice = _vector_choice(model, query, profiles)
            encoded += len(ids) + 1
        else:
            choice, used = _llm_choice(model, query, profiles)
            tokens = tokens + used if tokens is not None and isinstance(used, int) else None
        if not isinstance(choice, str) or not choice.strip() or choice == "NIL" or choice not in ids:
            choice = None
        expected = row["expected_entity_id"].strip()
        outcome = "abstained" if not choice else "hits" if choice == expected else "wrong"
        cases.append({
            "mention_id": row["mention_id"], "source_doc": row["source_doc"],
            "published_at": row.get("published_at"), "candidate_ids": ids,
            "suggestion": choice, "outcome": outcome,
            "feedback": {k: row[k] for k in ("expected_status", "expected_entity_id",
                         "reviewer_1", "reviewer_2", "annotation_note", "reviewed_at") if k in row},
        })
    counts = Counter(case["outcome"] for case in cases)
    report["ranking"] = {
        "hits": counts["hits"], "wrong": counts["wrong"], "abstained": counts["abstained"],
        "elapsed_seconds": perf_counter() - started, "calls": len(cases), "total_tokens": tokens,
        "encoded_texts": encoded, "cases": cases,
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=MENTION_BENCHMARK_PATH, help="逐条双审评测 CSV")
    parser.add_argument("--output", type=Path, required=True, help="独立实验 JSON 报告")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--embedding-dir", type=Path, help="本地句向量模型目录")
    options.add_argument("--llm-file", type=Path, help="本地 GGUF 对话模型")
    args = parser.parse_args()
    protected = (args.input, args.llm_file, COURSE_KB_PATH, MENTION_BENCHMARK_PATH)
    destination = args.output.resolve()
    if destination in {p.resolve() for p in protected if p} or (
        args.embedding_dir and destination.is_relative_to(args.embedding_dir.resolve())
    ):
        parser.error("请使用独立的报告文件，不能覆盖输入、参考库或模型")
    try:
        text = args.input.read_bytes().decode("utf-8")
        report = run_experiment(text, load_course_kb(), embedding_dir=args.embedding_dir, llm_file=args.llm_file)
        write_atomic_text(args.output, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    except (OSError, ValueError, ImportError, RuntimeError) as exc:
        parser.error(str(exc))
    print("评测完成" if report["official"]["ready"] else "尚未达到双审门槛，未运行模型或生成分数")


if __name__ == "__main__":
    main()
