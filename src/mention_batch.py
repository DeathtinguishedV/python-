"""CSV input and output shared by the course CLI and Streamlit app."""

from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from src.resolver import resolve_mention


REQUIRED_COLUMNS = ('mention_id', 'source_doc', 'mention')
EVIDENCE_COLUMNS = ('context', 'stock_code', 'credit_code', 'region')
RESULT_COLUMNS = ('entity_id', 'canonical_name', 'status', 'candidates', 'evidence')


def read_mentions_csv(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.reader(io.StringIO(text.removeprefix('\ufeff'), newline=''), strict=True)
    line = 1
    try:
        columns = next(reader, [])
        if not columns or any(not column.strip() for column in columns):
            raise ValueError('第 1 行需要非空 CSV 表头')
        if len(set(columns)) != len(columns):
            raise ValueError('第 1 行存在重复的列名')
        missing = [column for column in REQUIRED_COLUMNS if column not in columns]
        if missing:
            raise ValueError(f'第 1 行缺少必填列 {", ".join(missing)}')
        reserved = [column for column in RESULT_COLUMNS if column in columns]
        if reserved:
            raise ValueError(f'第 1 行含有结果保留列 {", ".join(reserved)}')

        rows = []
        ids = set()
        while True:
            line = reader.line_num + 1
            values = next(reader, None)
            if values is None:
                break
            if len(values) != len(columns):
                raise ValueError(f'第 {line} 行有 {len(values)} 列，表头要求 {len(columns)} 列')
            row = dict(zip(columns, values, strict=True))
            missing = [column for column in REQUIRED_COLUMNS if not row[column].strip()]
            if missing:
                raise ValueError(f'第 {line} 行必填值为空 {", ".join(missing)}')
            record_id = row['mention_id'].strip()
            if record_id in ids:
                raise ValueError(f'第 {line} 行的 mention_id 重复 {record_id!r}')
            ids.add(record_id)
            rows.append(row)
    except csv.Error as exc:
        raise ValueError(f'第 {line} 行 CSV 格式错误（{exc}）') from exc

    if not rows:
        raise ValueError(f'第 {line} 行起缺少提及记录')
    return columns, rows


def resolve_row(
    row: dict[str, str], kb: dict[str, Any], *, use_evidence: bool = True,
) -> dict[str, Any]:
    return resolve_mention(
        row['mention'], row.get('context', ''), kb,
        stock_code=row.get('stock_code', ''), credit_code=row.get('credit_code', ''),
        region=row.get('region', ''), use_evidence=use_evidence,
    )


def align_csv(text: str, kb: dict[str, Any]) -> tuple[list[str], list[dict[str, str]]]:
    columns, rows = read_mentions_csv(text)
    aligned_rows = []
    for row in rows:
        result = resolve_row(row, kb)
        aligned_rows.append({
            **row,
            'entity_id': result['entity_id'],
            'canonical_name': result['canonical_name'],
            'status': result['status'],
            'candidates': json.dumps(result['candidates'], ensure_ascii=False),
            'evidence': json.dumps(result['evidence'], ensure_ascii=False),
        })
    return [*columns, *RESULT_COLUMNS], aligned_rows


_FORMULA_PREFIXES = ("=", "+", "-", "@")


def _spreadsheet_cell(value: str) -> str:
    """Prefix formula-like cells so spreadsheet apps show text instead of evaluating them."""
    return "'" + value if value.startswith(_FORMULA_PREFIXES) else value


def render_csv(columns: list[str], rows: list[dict[str, str]], *, spreadsheet_safe: bool = False) -> str:
    output = io.StringIO(newline='')
    fieldnames = [
        _spreadsheet_cell(column) if spreadsheet_safe else column for column in columns
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        if spreadsheet_safe:
            writer.writerow({
                _spreadsheet_cell(column): (
                    _spreadsheet_cell(row[column]) if isinstance(row[column], str) else row[column]
                )
                for column in columns
            })
        else:
            writer.writerow({column: row[column] for column in columns})
    return output.getvalue()


def write_atomic_text(path: Path, text: str, *, encoding: str = 'utf-8') -> None:
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode='w', encoding=encoding, newline='', dir=path.parent,
            prefix=f'.{path.name}.', delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            stream.write(text)
        os.replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
