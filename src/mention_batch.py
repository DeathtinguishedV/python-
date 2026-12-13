"""CSV and JSON adapters shared by the course CLI and Streamlit app."""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
import io
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from src.common import spreadsheet_safe_value
from src.resolver import resolve_mention


REQUIRED_COLUMNS = ('mention_id', 'source_doc', 'mention')
EVIDENCE_COLUMNS = ('context', 'stock_code', 'credit_code', 'region')
RESULT_COLUMNS = ('entity_id', 'canonical_name', 'status', 'candidates', 'evidence')


def _check_columns(columns: list[str], where: str) -> None:
    if any(not isinstance(name, str) or not name.strip() for name in columns):
        raise ValueError(f'{where}的字段名不能为空')
    missing = [column for column in REQUIRED_COLUMNS if column not in columns]
    if missing:
        raise ValueError(f'{where}缺少必填字段 {", ".join(missing)}，请按模板补全')
    reserved = [column for column in RESULT_COLUMNS if column in columns]
    if reserved:
        raise ValueError(f'{where}含有结果保留字段 {", ".join(reserved)}，请使用未对齐的原始文件')


def _check_row(row: dict[str, Any], ids: set[str], where: str) -> None:
    for field in (*REQUIRED_COLUMNS, *EVIDENCE_COLUMNS):
        if field in row and not isinstance(row[field], str):
            raise ValueError(f'{where}的 {field} 需要使用字符串，请用双引号包住文本或代码')
    missing = [key for key in REQUIRED_COLUMNS if not row[key].strip()]
    if missing:
        raise ValueError(f'{where}必填值为空 {", ".join(missing)}')
    record_id = row['mention_id'].strip()
    if record_id in ids:
        raise ValueError(f'{where}的 mention_id 重复 {record_id!r}，请为每条记录填写不同的编号')
    ids.add(record_id)


def read_mentions_csv(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.reader(io.StringIO(text.removeprefix('\ufeff'), newline=''), strict=True)
    line = 1
    try:
        columns = next(reader, [])
        if not columns:
            raise ValueError('第 1 行需要非空 CSV 表头')
        if len(set(columns)) != len(columns):
            raise ValueError('第 1 行存在重复的列名')
        _check_columns(columns, '第 1 行')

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
            _check_row(row, ids, f'第 {line} 行')
            rows.append(row)
    except csv.Error as exc:
        raise ValueError(f'第 {line} 行 CSV 格式错误（{exc}）') from exc

    if not rows:
        raise ValueError(f'第 {line} 行起缺少提及记录')
    return columns, rows


def _validate_records(records: list[dict[str, Any]]) -> None:
    if not isinstance(records, list) or not records:
        raise ValueError('请输入非空记录数组，每条记录为一个对象')
    ids = set()
    for index, row in enumerate(records, 1):
        where = f'第 {index} 条记录'
        if not isinstance(row, dict):
            raise ValueError(f'{where}应为对象，请参考模板')
        _check_columns(list(row), where)
        _check_row(row, ids, where)


def _format(fmt: str) -> str:
    name = fmt.lower().removeprefix('.')
    if name not in ('csv', 'json'):
        raise ValueError('文件格式不支持，请使用 CSV 或 JSON 文件')
    return name


def _json_value(value: Any, index: int) -> Any:
    # object_pairs_hook preserves object keys as tuples until we know the record number.
    if isinstance(value, tuple):
        result = {}
        for key, item in value:
            key.encode('utf-8')
            if key in result:
                raise ValueError(f'第 {index} 条记录的 JSON 字段 {key!r} 重复')
            result[key] = _json_value(item, index)
        return result
    if isinstance(value, list):
        return [_json_value(item, index) for item in value]
    if isinstance(value, str):
        value.encode('utf-8')
    if isinstance(value, Decimal):
        number = float(value)
        if not math.isfinite(number) or value != Decimal(str(number)):
            raise ValueError(f'第 {index} 条记录含有无法精确保存的数字，请用双引号作为文本保存')
        return number
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f'第 {index} 条记录含有无效数字，请使用有限数值')
    return value


def read_json_line(text: str, index: int) -> Any:
    """Reject duplicate keys and invalid strings even in nested JSONL objects."""
    return _json_value(json.loads(text, object_pairs_hook=tuple), index)


def read_records(text: str, fmt: str) -> list[dict[str, Any]]:
    """Read and validate the entire input before resolving any mentions."""
    if _format(fmt) == 'csv':
        return read_mentions_csv(text)[1]
    try:
        data = json.loads(text.removeprefix('\ufeff'), object_pairs_hook=tuple, parse_float=Decimal)
        if not isinstance(data, list):
            raise ValueError('JSON 最外层应为数组，请使用方括号包住所有记录')
        rows = [_json_value(item, index) for index, item in enumerate(data, 1)]
    except json.JSONDecodeError as exc:
        raise ValueError(f'第 {exc.lineno} 行第 {exc.colno} 列 JSON 格式错误，请检查引号、逗号和括号') from exc
    except InvalidOperation as exc:
        raise ValueError('JSON 数字无法精确读取，请改用字符串') from exc
    except UnicodeEncodeError as exc:
        raise ValueError('JSON 包含不完整的 Unicode 字符，请检查输入文件') from exc
    except RecursionError as exc:
        raise ValueError('JSON 嵌套层级过多，请简化记录结构') from exc
    _validate_records(rows)
    return rows


def resolve_row(
    row: dict[str, Any], kb: dict[str, Any], *, use_evidence: bool = True,
) -> dict[str, Any]:
    return resolve_mention(
        row['mention'], row.get('context', ''), kb,
        stock_code=row.get('stock_code', ''), credit_code=row.get('credit_code', ''),
        region=row.get('region', ''), use_evidence=use_evidence,
    )


def align_records(records: list[dict[str, Any]], kb: dict[str, Any]) -> list[dict[str, Any]]:
    """Preserve each original record and append native, structured decision fields."""
    _validate_records(records)
    aligned_rows = []
    for row in records:
        result = resolve_row(row, kb)
        aligned_rows.append({**row, **{field: result[field] for field in RESULT_COLUMNS}})
    return aligned_rows


def _csv_rows(records: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {key: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, allow_nan=False)
         for key, value in row.items()}
        for row in records
    ]


def align_csv(text: str, kb: dict[str, Any]) -> tuple[list[str], list[dict[str, str]]]:
    columns, rows = read_mentions_csv(text)
    return [*columns, *RESULT_COLUMNS], _csv_rows(align_records(rows, kb))


def render_csv(columns: list[str], rows: list[dict[str, str]], *, spreadsheet_safe: bool = False) -> str:
    output = io.StringIO(newline='')
    fieldnames = [
        spreadsheet_safe_value(column) if spreadsheet_safe else column for column in columns
    ]
    if len(set(fieldnames)) != len(fieldnames):
        raise ValueError('导出 CSV 时列名重复，请重命名相似列后重试')
    if spreadsheet_safe and 'mention_id' in columns:
        ids = [spreadsheet_safe_value(row['mention_id']).strip() for row in rows]
        if len(set(ids)) != len(ids):
            raise ValueError('表格转义后记录编号会重复，请调整 mention_id 或使用 JSON')
    writer = csv.writer(output)
    writer.writerow(fieldnames)
    for row in rows:
        values = [row.get(column, '') for column in columns]
        writer.writerow([spreadsheet_safe_value(value) for value in values] if spreadsheet_safe else values)
    return output.getvalue()


def render_records(
    records: list[dict[str, Any]], fmt: str, *, spreadsheet_safe: bool = False,
) -> str:
    """Serialize records without mutating the original or the viewer's in-memory results."""
    if _format(fmt) == 'json':
        return json.dumps(records, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
    # JSON records need not have identical metadata fields. Preserve their first-seen order.
    keys = dict.fromkeys(key for row in records for key in row)
    columns = [key for key in keys if key not in RESULT_COLUMNS]
    columns.extend(key for key in RESULT_COLUMNS if key in keys)
    return render_csv(columns, _csv_rows(records), spreadsheet_safe=spreadsheet_safe)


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
