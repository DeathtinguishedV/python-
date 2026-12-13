import csv
from io import StringIO
from itertools import count
import unittest

from src.mention_evaluation import evaluate_mentions


HEADERS = (
    'mention_id', 'source_doc', 'mention', 'context', 'stock_code',
    'scenario', 'expected_status', 'expected_entity_id', 'annotation_status',
    'reviewer_1', 'reviewer_2', 'annotation_note',
)
SNAPSHOT = {'entities': [
    {'entity_id': 'org-1', 'standard_name': '甲方实业股份有限公司',
     'aliases': ['甲方实业', '联合公司'], 'security_code': '000001.SZ'},
    {'entity_id': 'org-2', 'standard_name': '乙方实业股份有限公司',
     'aliases': ['乙方实业', '联合公司'], 'security_code': '000002.SZ'},
]}


def as_csv(rows):
    buffer = StringIO(newline='')
    writer = csv.DictWriter(buffer, fieldnames=HEADERS)
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def verified_fixture():
    examples = [
        ('same_entity', '甲方实业', '', 'ALIGNED', 'org-1'),
        ('disambiguation', '联合公司', '000002.SZ', 'ALIGNED', 'org-2'),
        ('needs_review', '联合公司', '', 'NEEDS_REVIEW', ''),
        ('out_of_kb', '星际飞船控股', '', 'UNMATCHED', ''),
    ]
    sequence = count(1)
    rows = []
    for scenario, mention, code, status, entity_id in examples:
        for _ in range(10):
            index = next(sequence)
            rows.append(dict(
                mention_id=f'test-{index}', source_doc=f'doc-{index}', mention=mention,
                context=f'测试语境第{index}段。', stock_code=code, scenario=scenario,
                expected_status=status, expected_entity_id=entity_id, annotation_status='verified',
                reviewer_1='测试复核一', reviewer_2='测试复核二', annotation_note='合成测试标注',
            ))
    return rows


class MentionEvaluationTests(unittest.TestCase):
    def test_readiness_requires_verified_rows_and_each_scenario(self):
        rows = verified_fixture()
        rows[-1]['annotation_status'] = 'pending'
        rows[-1]['reviewer_1'] = ''
        rows[-1]['reviewer_2'] = ''
        extra = dict(rows[0], mention_id='extra', context='独立测试语境。')

        report = evaluate_mentions(as_csv([*rows, extra]), SNAPSHOT)

        self.assertEqual((report['verified_count'], report['pending_count']), (40, 1))
        self.assertEqual(report['scenario_counts']['out_of_kb'], 9)
        self.assertFalse(report['ready'])
        self.assertIsNone(report['baseline'])
        self.assertIsNone(report['evidence'])

    def test_reviewers_must_be_two_distinct_people(self):
        rows = verified_fixture()
        rows[0]['reviewer_2'] = ' 测试复核一 '

        with self.assertRaisesRegex(ValueError, 'test-1'):
            evaluate_mentions(as_csv(rows), SNAPSHOT)

    def test_duplicate_verified_inputs_across_sources_are_rejected(self):
        rows = verified_fixture()
        duplicate = dict(rows[0], mention_id='duplicate', source_doc='another-doc')

        with self.assertRaisesRegex(ValueError, 'duplicate'):
            evaluate_mentions(as_csv([*rows, duplicate]), SNAPSHOT)

    def test_equivalent_inputs_after_resolver_normalization_are_rejected(self):
        rows = verified_fixture()
        rows[0]['mention'] = '甲方实业股份有限公司'
        variant = dict(rows[0], mention_id='variant', mention='甲方实业（股份有限公司）')

        with self.assertRaisesRegex(ValueError, 'variant'):
            evaluate_mentions(as_csv([*rows, variant]), SNAPSHOT)

    def test_identifier_syntax_is_preserved_in_deduplication(self):
        rows = verified_fixture()
        first = dict(rows[0], mention_id='code-a', context='证券代码 300408.SZ')
        second = dict(rows[0], mention_id='code-b', context='证券代码 300408SZ')

        report = evaluate_mentions(as_csv([*rows, first, second]), SNAPSHOT)

        self.assertEqual(report['verified_count'], 42)

    def test_invalid_expected_entity_or_scenario_outcome_is_rejected(self):
        examples = [
            {'expected_entity_id': 'unknown-id'},
            {'expected_status': 'UNMATCHED', 'expected_entity_id': ''},
        ]
        for invalid in examples:
            with self.subTest(invalid=invalid):
                rows = verified_fixture()
                rows[0].update(invalid)
                with self.assertRaisesRegex(ValueError, 'test-1'):
                    evaluate_mentions(as_csv(rows), SNAPSHOT)

    def test_metrics_separate_wrong_ids_and_unsafe_links(self):
        rows = verified_fixture()
        rows[0]['expected_entity_id'] = 'org-2'
        rows[-1]['mention'] = '甲方实业'

        report = evaluate_mentions(as_csv(rows), SNAPSHOT)

        self.assertTrue(report['ready'])
        baseline = report['baseline']['overall']
        self.assertEqual((baseline['count'], baseline['aligned_count']), (40, 11))
        self.assertEqual((baseline['correct_links'], baseline['wrong_links'], baseline['unsafe_auto_links']),
                         (9, 1, 1))
        self.assertEqual((baseline['needs_review_count'], baseline['unmatched_count']), (20, 9))
        self.assertEqual(baseline['precision'], 9 / 11)
        self.assertEqual(baseline['coverage'], 11 / 40)
        self.assertIsNone(report['baseline']['by_scenario']['needs_review']['precision'])

        evidence = report['evidence']['overall']
        self.assertEqual((evidence['correct_links'], evidence['wrong_links'], evidence['unsafe_auto_links']),
                         (19, 1, 1))
        cases = {case['mention_id']: case for case in report['cases']}
        self.assertEqual(cases['test-1']['evidence']['error'], 'wrong_entity')
        self.assertEqual(cases['test-40']['evidence']['error'], 'unsafe_auto_link')
