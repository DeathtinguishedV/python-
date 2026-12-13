"""Evaluate course links on independently reviewed entity mentions."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any

from src.common import normalize_text
from src.mention_batch import EVIDENCE_COLUMNS, read_mentions_csv, resolve_row


SCENARIO_STATUS = {
    'same_entity': 'ALIGNED',
    'disambiguation': 'ALIGNED',
    'needs_review': 'NEEDS_REVIEW',
    'out_of_kb': 'UNMATCHED',
}
ANNOTATION_COLUMNS = (
    'scenario', 'expected_status', 'expected_entity_id', 'annotation_status',
    'reviewer_1', 'reviewer_2', 'annotation_note',
)
MINIMUM_PER_SCENARIO = 10


def _review_token(value: str) -> str:
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


_CODE_TOKEN = re.compile(r"[0-9A-Z]{2,}(?:\.[0-9A-Z]{2})?")


def _input_token(field: str, value: str) -> str:
    """Normalize like the resolver, but keep punctuation that changes code recognition."""
    normalized = unicodedata.normalize('NFKC', value).strip().upper()
    if field in ('stock_code', 'credit_code'):
        return normalized
    if field == 'mention' and _CODE_TOKEN.fullmatch(normalized):
        return normalized
    base = normalize_text(value)
    if field == 'context':
        codes = ','.join(_CODE_TOKEN.findall(normalized))
        return f'{base}|{codes}'
    return base


def _verified_rows(rows: list[dict[str, str]], entity_ids: set[str]) -> list[dict[str, str]]:
    verified = []
    seen_inputs = set()
    for row in rows:
        record = row['mention_id']
        scenario = row['scenario'].strip()
        if scenario not in SCENARIO_STATUS:
            raise ValueError(f'{record} 的评测场景无效 {scenario!r}')

        annotation_status = row['annotation_status'].strip()
        if annotation_status == 'pending':
            continue
        if annotation_status != 'verified':
            raise ValueError(f'{record} 的审核状态须为 pending 或 verified')

        reviewer_1 = _review_token(row['reviewer_1'])
        reviewer_2 = _review_token(row['reviewer_2'])
        if not reviewer_1 or not reviewer_2 or reviewer_1 == reviewer_2 or not row['annotation_note'].strip():
            raise ValueError(f'{record} 的已核验标注需要两位不同复核者及核验说明')

        expected_status = row['expected_status'].strip()
        expected_id = row['expected_entity_id'].strip()
        if expected_status != SCENARIO_STATUS[scenario]:
            raise ValueError(f'{record} 的预期状态与场景 {scenario} 不匹配')
        if expected_status == 'ALIGNED' and expected_id not in entity_ids:
            raise ValueError(f'{record} 的预期实体 ID 未在参考库中 {expected_id!r}')
        if expected_status != 'ALIGNED' and expected_id:
            raise ValueError(f'{record} 的待复核或未匹配标注须留空预期实体 ID')

        model_input = tuple(_input_token(field, row.get(field, '')) for field in ('mention', *EVIDENCE_COLUMNS))
        if model_input in seen_inputs:
            raise ValueError(f'{record} 与另一条已核验记录的名称及证据输入重复')
        seen_inputs.add(model_input)
        verified.append({
            **row, 'scenario': scenario, 'expected_status': expected_status, 'expected_entity_id': expected_id,
        })
    return verified


def _prediction(row: dict[str, str], result: dict[str, Any]) -> dict[str, Any]:
    status = result['status']
    entity_id = result['entity_id']
    expected_status = row['expected_status']
    error = None
    if status == 'ALIGNED':
        if expected_status != 'ALIGNED':
            error = 'unsafe_auto_link'
        elif entity_id != row['expected_entity_id']:
            error = 'wrong_entity'
    elif status != expected_status:
        error = 'wrong_status'
    return {'status': status, 'entity_id': entity_id, 'error': error, 'evidence': result['evidence']}


def _metrics(predictions: list[dict[str, Any]]) -> dict[str, float | int | None]:
    statuses = Counter(prediction['status'] for prediction in predictions)
    errors = Counter(prediction['error'] for prediction in predictions)
    count = len(predictions)
    aligned = statuses['ALIGNED']
    correct = aligned - errors['wrong_entity'] - errors['unsafe_auto_link']
    return {
        'count': count,
        'aligned_count': aligned,
        'correct_links': correct,
        'wrong_links': errors['wrong_entity'],
        'unsafe_auto_links': errors['unsafe_auto_link'],
        'needs_review_count': statuses['NEEDS_REVIEW'],
        'unmatched_count': statuses['UNMATCHED'],
        'coverage': aligned / count if count else None,
        'review_rate': statuses['NEEDS_REVIEW'] / count if count else None,
        'unmatched_rate': statuses['UNMATCHED'] / count if count else None,
        'precision': correct / aligned if aligned else None,
    }


def evaluate_mentions(text: str, kb: dict[str, Any]) -> dict[str, Any]:
    columns, rows = read_mentions_csv(text)
    missing = [column for column in ANNOTATION_COLUMNS if column not in columns]
    if missing:
        raise ValueError(f'第 1 行缺少评测列 {", ".join(missing)}')

    if 'snapshot_version' not in columns and str(kb.get('snapshot_version', '')).startswith('full-'):
        raise ValueError('完整库需要注明对应版本的独立评测集')
    if 'snapshot_version' in columns and any(
        row['snapshot_version'] != kb.get('snapshot_version') for row in rows
    ):
        raise ValueError('评测文件的参考库版本与当前快照不一致，请使用对应版本的标注')

    verified = _verified_rows(rows, {entity['entity_id'] for entity in kb['entities']})
    scenarios = Counter(row['scenario'] for row in verified)
    ready = all(scenarios[name] >= MINIMUM_PER_SCENARIO for name in SCENARIO_STATUS)
    report = {
        'snapshot_version': kb.get('snapshot_version'),
        'verified_count': len(verified),
        'pending_count': len(rows) - len(verified),
        'ready': ready,
        'scenario_counts': {name: scenarios[name] for name in SCENARIO_STATUS},
        'baseline': None,
        'evidence': None,
        'cases': [],
    }
    if not ready:
        return report

    predictions = []
    for row in verified:
        baseline = _prediction(row, resolve_row(row, kb, use_evidence=False))
        evidence = _prediction(row, resolve_row(row, kb))
        predictions.append({
            'mention_id': row['mention_id'], 'mention': row['mention'], 'source_doc': row['source_doc'],
            'scenario': row['scenario'], 'expected_status': row['expected_status'],
            'expected_entity_id': row['expected_entity_id'], 'baseline': baseline, 'evidence': evidence,
        })
    for method in ('baseline', 'evidence'):
        report[method] = {
            'overall': _metrics([row[method] for row in predictions]),
            'by_scenario': {
                name: _metrics([row[method] for row in predictions if row['scenario'] == name])
                for name in SCENARIO_STATUS
            },
        }
    report['cases'] = [row for row in predictions if row['baseline']['error'] or row['evidence']['error']]
    return report
