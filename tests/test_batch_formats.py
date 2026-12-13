import csv
import io
import json
import unittest

from src.common import DEMO_MENTIONS_PATH, load_course_kb
from src.mention_batch import RESULT_COLUMNS, align_csv, align_records, read_records, render_records


RECORD = {'mention_id': '001', 'source_doc': '公告', 'mention': '通富微电', 'stock_code': '002156'}


class BatchFormatTests(unittest.TestCase):
    def test_csv_and_json_share_the_same_results_and_preserve_original_fields(self):
        kb = load_course_kb()
        text = DEMO_MENTIONS_PATH.read_text(encoding='utf-8-sig')
        records = read_records(text, '.CSV')
        from_csv = align_records(records, kb)
        from_json = align_records(read_records('\ufeff' + json.dumps(records), 'json'), kb)

        self.assertEqual(from_csv, from_json)
        self.assertFalse(set(records[0]).intersection(RESULT_COLUMNS))
        self.assertEqual(list(from_csv[0]), [*records[0], *RESULT_COLUMNS])
        self.assertEqual(from_csv[0]['stock_code'], '002156')
        self.assertIsInstance(from_csv[0]['candidates'], list)
        self.assertIsInstance(from_csv[0]['evidence'], list)
        self.assertEqual(json.loads(render_records(from_json, 'json')), from_json)
        serialized = csv.DictReader(io.StringIO(render_records(from_csv, 'csv'), newline=''))
        self.assertEqual(list(serialized), align_csv(text, kb)[1])

    def test_extra_json_fields_keep_types_and_different_keys(self):
        extra = {'notes': ['多行\n说明', {'flag': True}], 'number': 27, 'missing': None}
        rows = [dict(RECORD, extra=extra), dict(RECORD, mention_id='002', value=False)]
        aligned = align_records(read_records(json.dumps(rows), 'json'), load_course_kb())
        saved = json.loads(render_records(aligned, 'json'))
        self.assertEqual(saved[0]['extra'], extra)
        self.assertNotIn('extra', saved[1])
        self.assertIs(saved[1]['value'], False)
        export = csv.DictReader(io.StringIO(render_records(aligned, 'csv'), newline=''))
        first, second = list(export)
        self.assertEqual(first['value'], '')
        self.assertEqual(json.loads(first['extra']), extra)
        self.assertIs(json.loads(second['value']), False)
        self.assertEqual(export.fieldnames[-5:], list(RESULT_COLUMNS))

    def test_json_errors_identify_bad_record_and_field(self):
        for invalid, field in [
            ([], '对象'), ({}, 'mention_id'), (dict(RECORD, mention_id=' 001 '), '重复'),
            (dict(RECORD, mention_id=1), 'mention_id'), (dict(RECORD, mention=' '), 'mention'),
            (dict(RECORD, stock_code=2156), 'stock_code'), (dict(RECORD, region=None), 'region'),
            (dict(RECORD, context=['甲']), 'context'), (dict(RECORD, status='ALIGNED'), 'status'),
        ]:
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, f'第 2 条.*{field}'):
                    read_records(json.dumps([RECORD, invalid]), 'json')

    def test_json_rejects_duplicate_keys_and_non_finite_numbers_in_metadata(self):
        for extra in ['"mention":"另一个值"', '"info":{"k":1,"k":2}',
                      '"n": NaN', '"n": [Infinity]', '"n": -Infinity', '"n": 1e500']:
            invalid = json.dumps(dict(RECORD, mention_id='002'))[:-1] + ',' + extra + '}'
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, '第 2 条'):
                read_records('[' + json.dumps(RECORD) + ',' + invalid + ']', 'json')

    def test_invalid_top_level_format_or_malformed_json(self):
        for source in ['{}', '[]', 'null', '123']:
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, '数组'):
                read_records(source, 'json')
        with self.assertRaisesRegex(ValueError, '第 2 行'):
            read_records('[\n{"a": }]', 'json')
        for fn, value in [(read_records, 'text'), (render_records, [RECORD])]:
            with self.assertRaisesRegex(ValueError, 'CSV.*JSON'):
                fn(value, 'xls')

    def test_csv_formula_safety_in_headers_and_cells_does_not_change_json(self):
        row = {**RECORD, '  @header': '\t=1+1', 'memo': '\r\n +1', 'note': ' -2'}
        saved = list(csv.DictReader(io.StringIO(
            render_records([row], 'csv', spreadsheet_safe=True), newline='',
        )))[0]
        self.assertEqual(saved["'  @header"], "'\t=1+1")
        self.assertEqual(saved['memo'], "'\r\n +1")
        self.assertEqual(saved['note'], "' -2")
        self.assertEqual(json.loads(render_records([row], 'json', spreadsheet_safe=True)), [row])
        collision = {**row, "'  @header": '独立列'}
        with self.assertRaisesRegex(ValueError, '列名'):
            render_records([collision], 'csv', spreadsheet_safe=True)

    def test_large_decimals_and_escaped_ids_cannot_silently_change(self):
        for token in ('9007199254740993.00', '1e-330'):
            with self.assertRaisesRegex(ValueError, '精确'):
                read_records('[' + json.dumps(RECORD)[:-1] + ', "amount":' + token + '}]', 'json')
        rows = [dict(RECORD, mention_id=x) for x in ('=01', "'=01")]
        with self.assertRaisesRegex(ValueError, '编号'):
            render_records(rows, 'csv', spreadsheet_safe=True)
        self.assertEqual(json.loads(render_records(rows, 'json')), rows)

    def test_direct_batch_calls_do_not_overwrite_reserved_fields(self):
        with self.assertRaisesRegex(ValueError, 'entity_id'):
            align_records([dict(RECORD, entity_id='org-old')], load_course_kb())
