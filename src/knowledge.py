"""Build a versioned snapshot from the curated legacy data and persistent ID registry."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from src.common import DATA, KB_PATH, load_course_kb, unique


def lookup_id(kb: dict[str, Any], identifier: str) -> str | None:
    """Translate an exact historical credit code, ticker or internal ID."""
    key = (identifier or "").strip().upper()
    if not key:
        return None
    matches = {
        e["entity_id"] for e in kb["entities"]
        if any((e.get(field) or "").upper() == key
               for field in ("entity_id", "security_code", "unified_social_credit_code"))
    }
    return next(iter(matches)) if len(matches) == 1 else None


def _merge_evidence(row: dict, course: dict, registration: dict) -> None:
    # Retain earlier sources and any manually added aliases when migrating desktop data.
    row["aliases"] = unique([*row.get("aliases", []), *registration.get("aliases", []),
                             *course.get("aliases", [])])
    row["historical_names"] = unique([*row.get("historical_names", []), *course.get("historical_names", [])])
    terms = row.setdefault("evidence_terms", {})
    for field, values in course.get("evidence_terms", {}).items():
        terms[field] = unique([*terms.get(field, []), *values])
    sources = row.setdefault("sources", [])
    for source in course.get("sources", []):
        if source not in sources:
            sources.append(source)
    if url := row.get("entity_id_source_url"):
        if not any(s.get("url") == url for s in sources):
            sources.append({"title": row.get("entity_id_source_title"), "url": url,
                            "claims": row.get("entity_id_note") or "法人身份核验"})
    for key in ("alias_note", "source_checked_on"):
        if key in course:
            row.setdefault(key, course[key])


def upgrade_kb(legacy: dict[str, Any]) -> dict[str, Any]:
    """Convert in memory only. Unregistered or conflicting rows need manual review."""
    registry = json.loads((DATA / "identity_registry.json").read_text(encoding="utf-8-sig"))["entities"]
    course = {e["entity_id"]: e for e in load_course_kb()["entities"]}
    by_code = {e["security_code"] or e["credit_code"]: key for key, e in registry.items()}
    if len(by_code) != len(registry) or None in by_code:
        raise ValueError("实体登记表存在重复或缺失的身份标识")

    snapshot = deepcopy(legacy)
    seen = set()
    for row in snapshot["entities"]:
        ticker = row.get("security_code") or None
        old = row.get("entity_id")
        credit = row.get("unified_social_credit_code", old) or None
        key = by_code.get(ticker or credit)
        if key is None:
            raise ValueError(f"{row['standard_name']} 尚未登记内部 ID，请核对身份并更新登记表")
        if key in seen:
            raise ValueError(f"参考库存在重复实体 {key}")
        seen.add(key)
        entry = registry[key]
        reference = course.get(key, {})
        if (row["standard_name"] != entry["standard_name"] or ticker != entry["security_code"]
                or old not in (None, key, credit, ticker)):
            raise ValueError(f"{key} 主体名称或标识冲突，请核对登记表")
        if credit and credit == entry.get("obsolete_credit_code"):
            # The original Windows bundle attributed the subsidiary's code to the issuer.
            credit = None
            disclosure = reference["sources"][0]
            row.update(registered_region=reference["evidence_terms"]["region"][0],
                       entity_id_status="not_applicable_foreign_registered",
                       entity_id_source_title=disclosure["title"], entity_id_source_url=disclosure["url"],
                       entity_id_verified_at=reference["source_checked_on"],
                       entity_id_note=reference["sources"][1]["claims"])
        if credit != entry["credit_code"]:
            raise ValueError(f"{key} 统一社会信用代码冲突，请核对登记表")
        row.update(entity_id=key, unified_social_credit_code=credit)
        _merge_evidence(row, reference, entry)

    entities = snapshot["entities"]
    entities.sort(key=lambda e: e["entity_id"])
    if "entity_id_verification" in snapshot:
        snapshot["entity_id_verification"].update(
            verified_count=sum(bool(e["unified_social_credit_code"]) for e in entities),
            not_applicable_foreign_count=sum(
                e.get("entity_id_status") == "not_applicable_foreign_registered" for e in entities),
        )
    payload = json.dumps(entities, ensure_ascii=False, sort_keys=True).encode("utf-8")
    snapshot.update(schema_version="2.0", primary_key="entity_id",
                    primary_key_note="稳定内部 ID。证券代码和统一社会信用代码作为独立属性保存。",
                    snapshot_version="full-" + sha256(payload).hexdigest()[:16])
    return snapshot


def load_full_kb(path: Path | None = None) -> dict[str, Any]:
    """Read a legacy or migrated file without regenerating the course snapshot."""
    return upgrade_kb(json.loads((path or KB_PATH).read_text(encoding="utf-8-sig")))
