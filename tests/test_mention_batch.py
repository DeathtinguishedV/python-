import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.mention_batch import align_csv, read_mentions_csv, render_csv, write_atomic_text


class MentionBatchTests(unittest.TestCase):
    def test_bom_and_quoted_values_round_trip_in_original_order(self):
        source = (
            '\ufeffsource_doc,mention_id,mention,stock_code,extra\r\n'
            'a.pdf,r1,甲方实业,002156,"保留,引号""与\r\n换行"\r\n'
        )

        headers, rows = read_mentions_csv(source)
        exported = list(csv.reader(io.StringIO(render_csv(headers, rows), newline='')))

        self.assertEqual(headers, ['source_doc', 'mention_id', 'mention', 'stock_code', 'extra'])
        self.assertEqual(exported[1], ['a.pdf', 'r1', '甲方实业', '002156', '保留,引号"与\r\n换行'])

    def test_csv_errors_include_the_input_line(self):
        examples = [
            ('', 1),
            ('mention_id,source_doc\n1,a\n', 1),
            ('mention_id,source_doc,mention,mention\n', 1),
            ('mention_id,source_doc,mention,entity_id\n', 1),
            ('mention_id,source_doc,mention\n', 2),
            ('mention_id,source_doc,mention\n1,a\n', 2),
            ('mention_id,source_doc,mention\n1, ,甲\n', 2),
            ('mention_id,source_doc,mention\n1,a,"不闭合\n', 2),
            ('mention_id,source_doc,mention\n1,a,甲\n 1 ,b,乙\n', 3),
        ]
        for source, line in examples:
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, f'第 {line} 行'):
                    read_mentions_csv(source)

    def test_align_csv_preserves_rows_and_serializes_evidence(self):
        snapshot = {'entities': [{
            'entity_id': 'org-1',
            'standard_name': '通富微电子股份有限公司',
            'aliases': ['通富微电'],
            'security_code': '002156.SZ',
        }]}
        source = (
            'mention_id,source_doc,mention,stock_code,comment\n'
            'r1,first,通富微电,002156,保留\n'
            'r2,second,宇宙飞船控股,,仍保留\n'
        )

        headers, rows = align_csv(source, snapshot)

        self.assertEqual(headers[-5:], ['entity_id', 'canonical_name', 'status', 'candidates', 'evidence'])
        self.assertEqual([row['mention_id'] for row in rows], ['r1', 'r2'])
        linked, unlinked = rows
        self.assertEqual((linked['stock_code'], linked['comment']), ('002156', '保留'))
        self.assertEqual((linked['entity_id'], linked['status']), ('org-1', 'ALIGNED'))
        self.assertEqual(json.loads(linked['candidates'])[0]['entity_id'], 'org-1')
        self.assertTrue(json.loads(linked['evidence']))
        self.assertEqual((unlinked['entity_id'], unlinked['canonical_name'], unlinked['status']),
                         ('', '', 'UNMATCHED'))

    def test_spreadsheet_safe_export_escapes_formula_cells(self):
        headers = ['mention_id', 'source_doc', 'mention', 'note']
        rows = [{'mention_id': '1', 'source_doc': 'doc', 'mention': '=CMD()', 'note': '-1'}]

        safe = list(csv.reader(io.StringIO(render_csv(headers, rows, spreadsheet_safe=True), newline='')))
        self.assertEqual(safe[1][2], "'=CMD()")
        self.assertEqual(safe[1][3], "'-1")

        exact = list(csv.reader(io.StringIO(render_csv(headers, rows), newline='')))
        self.assertEqual(exact[1][2], '=CMD()')

    def test_atomic_write_retains_previous_file_if_encoding_fails(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / 'result.csv'
            output.write_text('old\n', encoding='utf-8')

            with self.assertRaises(UnicodeEncodeError):
                write_atomic_text(output, '新结果\n', encoding='ascii')
            self.assertEqual(output.read_text(encoding='utf-8'), 'old\n')
            self.assertEqual(list(Path(directory).iterdir()), [output])

            write_atomic_text(output, '新结果\n')
            self.assertEqual(output.read_text(encoding='utf-8'), '新结果\n')
