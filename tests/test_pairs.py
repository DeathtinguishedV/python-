import json
import unittest
from src.common import BENCHMARK_PATH, MENTION_BENCHMARK_PATH, load_course_kb
from src.evaluator import evaluate, metrics
from src.knowledge import load_full_kb
from src.mention_evaluation import evaluate_mentions
from src.resolver import resolve_mention


class PairTests(unittest.TestCase):
    def setUp(self):
        self.kb = load_full_kb()
        self.example = dict(sample_id='a', mention_a='通富微电', mention_b='002156',
                            annotation_status='verified', gold_same=True)

    def test_imported_verified_set_and_unmodified_pending_archive(self):
        rows = json.loads(BENCHMARK_PATH.read_bytes())
        self.assertEqual(sum(r['gold_same'] is False for r in rows), 113)
        result = evaluate(rows, self.kb)
        self.assertEqual([result[k] for k in ('sample_count', 'unique_sample_count', 'duplicate_count',
                                              'pending_count', 'labeled_count', 'positive_count')],
                         [116, 87, 29, 2, 85, 0])
        self.assertEqual(result['baseline']['fp'], 10)
        self.assertEqual(result['improved']['fp'], 0)
        self.assertEqual(result['resolved_pair_count'] + result['abstained_pair_count'], 85)
        self.assertIsNone(result['improved']['recall'])
        self.assertIsNone(result['improved']['f1'])
        for row in result['predictions']:
            if not row['resolved']:
                self.assertEqual(row['verdict'], 'NEEDS_REVIEW')
            if row['sample_id'].startswith('P15-'):
                self.assertEqual(row['improved_b'], 'org-0006')
        original = BENCHMARK_PATH.with_name('alignment_test_set.json')
        self.assertIsNone(evaluate(json.loads(original.read_bytes()), self.kb)['improved'])

    def test_only_verified_booleans_and_unordered_unique_pairs(self):
        for label in ('false', 0, 1):
            with self.assertRaises(ValueError):
                evaluate([dict(self.example, gold_same=label)], self.kb)
        pending = dict(self.example, annotation_status='pending')
        self.assertEqual(evaluate([pending], self.kb)['labeled_count'], 0)
        other = dict(self.example, sample_id='b', mention_a='002156', mention_b='通富微电')
        report = evaluate([pending, other], self.kb)
        self.assertEqual(report['duplicate_sample_ids'], ['a'])
        self.assertEqual(report['improved']['tp'], 1)
        with self.assertRaisesRegex(ValueError, '冲突'):
            evaluate([self.example, dict(other, gold_same=False)], self.kb)
        self.assertEqual(metrics([True, True, False], [True, False, True])['f1'], 0.5)

    def test_codes_and_context_keep_significant_punctuation_in_both_orders(self):
        positive = dict(self.example, mention_b='002156.SZ')
        missing_dot = dict(positive, sample_id='b', mention_b='002156SZ')
        for rows in ([positive, missing_dot], [missing_dot, positive]):
            report = evaluate(rows, self.kb)
            self.assertEqual(report['unique_sample_count'], 2)
            self.assertEqual(report['improved']['tp'], 1)
            self.assertEqual(report['abstained_pair_count'], 1)
        by_context = [dict(self.example, sample_id=code, context='证券代码为' + code)
                      for code in ('300408.SZ', '300408SZ')]
        self.assertEqual(evaluate(by_context, self.kb)['unique_sample_count'], 2)
        fullwidth = dict(positive, sample_id='c', mention_b=' ００２１５６．ｓｚ ')
        self.assertEqual(evaluate([positive, fullwidth], self.kb)['unique_sample_count'], 1)

    def test_pending_duplicates_cannot_override_verified_label(self):
        for status, gold in [('pending', None), ('pending', False), ('verified', None)]:
            duplicate = dict(self.example, sample_id='b', annotation_status=status, gold_same=gold)
            for rows in ([duplicate, self.example], [self.example, duplicate]):
                report = evaluate(rows, self.kb)
                self.assertEqual(report['duplicate_sample_ids'], ['b'])
                self.assertEqual(report['improved']['tp'], 1)
                self.assertEqual(report['pending_count'], 0)

    def test_pair_snapshot_must_match_when_provided(self):
        current = dict(self.example, snapshot_version=self.kb['snapshot_version'])
        self.assertEqual(evaluate([current], self.kb)['labeled_count'], 1)
        for status in ('verified', 'pending'):
            stale = dict(current, sample_id='stale', snapshot_version='full-stale', annotation_status=status)
            with self.assertRaisesRegex(ValueError, '版本'):
                evaluate([current, stale], self.kb)

    def test_version_mismatch_rejected_even_if_pending(self):
        text = MENTION_BENCHMARK_PATH.read_text()
        wrong = '\n'.join(line + (',snapshot_version' if i == 0 else ',stale')
                          for i, line in enumerate(text.splitlines()))
        with self.assertRaisesRegex(ValueError, '版本'):
            evaluate_mentions(wrong, load_course_kb())

    def test_shared_short_name_and_counterparty(self):
        self.assertEqual(resolve_mention('三环集团', '供应商证券代码为300408.SZ。', self.kb)['status'],
                         'NEEDS_REVIEW')
        self.assertEqual(resolve_mention('三环集团', '潮州三环（集团）股份有限公司发布公告。', self.kb)['entity_id'],
                         'org-0002')
