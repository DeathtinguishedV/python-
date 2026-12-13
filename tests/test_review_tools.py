from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.common import MENTION_BENCHMARK_PATH, load_course_kb
from src.mention_batch import read_mentions_csv, render_csv
from src.mention_evaluation import evaluate_mentions
from tools.review_mentions import check_full, merge, prepare


def read(path):
    return read_mentions_csv(path.read_text(encoding='utf-8-sig'))[1]


def write(path, rows):
    path.write_text(render_csv(list(rows[0]), rows), encoding='utf-8-sig')


class ReviewToolTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.first, self.second = prepare(self.folder, ['测试甲', '测试乙'])
        self.output = self.folder / 'consensus.csv'

    def test_blind_sheets_hide_proposals_and_keep_every_source(self):
        a, b = read(self.first), read(self.second)
        self.assertEqual(len(a), 40)
        self.assertEqual(len(b), 40)
        self.assertTrue({r['mention_id'] for r in a}.isdisjoint({r['mention_id'] for r in b}))
        self.assertNotIn('annotation_note', a[0])
        self.assertNotIn('expected_status', a[0])
        self.assertNotIn('annotation_status', a[0])
        self.assertTrue(all(not r['scenario'] and not r['expected_entity_id'] for r in a + b))
        self.assertEqual(sum(bool(r['extra_source']) for r in a), 3)
        self.assertCountEqual([r['source_doc'] for r in a], [r['source_doc'] for r in read(MENTION_BENCHMARK_PATH)])
        report = merge(self.first, self.second, self.output)
        self.assertEqual(report['pending_count'], 40)
        self.assertFalse(report['ready'])
        self.assertTrue(all(not r['expected_status'] for r in read(self.output)))

    def test_only_independent_consensus_counts_and_row_order_is_immaterial(self):
        for path in (self.first, self.second):
            rows = read(path)
            for row in rows:
                if row['mention'] == '通富微电':
                    row.update(scenario='same_entity', expected_entity_id='org-0001',
                               source_location='测试页', reason='测试依据' + row['reviewer_id'])
                elif row['mention'] == '中芯国际':
                    row.update(scenario='same_entity', source_location='测试页', reason='测试分歧',
                               expected_entity_id='org-0001' if path == self.first else 'org-0006')
            write(path, rows[::-1])
        report = merge(self.first, self.second, self.output)
        self.assertEqual(report['verified_count'], 1)
        self.assertIsNone(report['evidence'])
        self.assertEqual(evaluate_mentions(self.output.read_text(encoding='utf-8-sig'), load_course_kb()), report)
        by_id = {r['mention_id']: r for r in read(self.output)}
        self.assertEqual(by_id['E01']['annotation_status'], 'verified')
        self.assertIn('测试依据测试甲', by_id['E01']['annotation_note'])
        self.assertIn('测试依据测试乙', by_id['E01']['annotation_note'])
        self.assertEqual(by_id['E10']['annotation_status'], 'pending')
        self.assertEqual(by_id['E10']['expected_entity_id'], '')

    def test_cannot_submit_the_same_person_twice_or_overwrite_a_file(self):
        with self.assertRaises(ValueError):
            prepare(self.folder, ['Ａ组', ' a组 '])
        with self.assertRaises(ValueError):
            merge(self.first, self.first, self.output)
        before = self.first.read_bytes()
        with self.assertRaises(FileExistsError):
            merge(self.first, self.second, self.first)
        with self.assertRaises(FileExistsError):
            prepare(self.folder, ['甲', '乙'])
        self.assertEqual(self.first.read_bytes(), before)

    def test_rejects_tampering_incomplete_evidence_and_forged_consensus(self):
        original = read(self.second)
        for change in [
            {'mention_id': '伪造'}, {'context': '篡改上下文'}, {'source_doc': '篡改来源'},
            {'annotation_status': 'verified'}, {'reviewer_id': '测试甲'},
            {'scenario': 'same_entity', 'expected_entity_id': 'org-0001', 'reason': '无定位'},
            {'scenario': 'same_entity', 'expected_entity_id': 'org-9999', 'reason': '测试', 'source_location': '页1'},
            {'scenario': 'out_of_kb', 'expected_entity_id': 'org-0001', 'reason': '测试', 'source_location': '页1'},
        ]:
            with self.subTest(change):
                rows = [dict(row) for row in original]
                rows[0].update(change)
                write(self.second, rows)
                with self.assertRaises(ValueError):
                    merge(self.second, self.first, self.output)
                self.assertFalse(self.output.exists())
        write(self.second, original[:-1])
        with self.assertRaises(ValueError):
            merge(self.second, self.first, self.output)

    def test_snapshot_content_change_with_unchanged_version_invalidates_old_forms(self):
        kb = load_course_kb()
        kb['entities'][0]['aliases'].append('测试修改')
        with patch('tools.review_mentions.load_course_kb', return_value=kb):
            with self.assertRaises(ValueError):
                merge(self.first, self.second, self.output)
        self.assertFalse(self.output.exists())

    def test_full_snapshot_requires_replacing_all_ten_out_of_kb_examples(self):
        self.assertEqual(set(check_full()), {f'E{i}' for i in range(31, 41)})
