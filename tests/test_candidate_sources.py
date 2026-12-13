"""Cross-check candidate provenance in the checked-in JSONL, without network access."""
import json
from pathlib import Path
import unittest
from urllib.parse import parse_qs, urlsplit

from src.common import BENCHMARK_PATH, DEMO_MENTIONS_PATH, MENTION_BENCHMARK_PATH, load_course_kb, normalize_text
from src.evaluator import evaluate
from src.knowledge import load_full_kb
from src.mention_batch import read_mentions_csv
from src.mention_evaluation import evaluate_mentions


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = 'data/raw/collection/financial_text_20261205_191701.jsonl'
BENCHMARK = ROOT / 'benchmark'


class CandidateSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kb = load_full_kb()
        cls.archive = [json.loads(line) for line in (ROOT / ARCHIVE).read_text(encoding='utf-8').splitlines()]
        cls.held_out = '\n'.join(p.read_text(encoding='utf-8-sig') for p in (
            MENTION_BENCHMARK_PATH, DEMO_MENTIONS_PATH, ROOT / 'demo/announcements.json',
            BENCHMARK_PATH, BENCHMARK / 'alignment_test_set.json',
        ))
        cls.out_text = (BENCHMARK / 'full_out_of_kb_candidates.csv').read_text(encoding='utf-8-sig')
        cls.out = read_mentions_csv(cls.out_text)[1]
        cls.pairs = json.loads((BENCHMARK / 'positive_pair_candidates.json').read_text(encoding='utf-8'))

    def check_excerpt(self, mention, source):
        self.assertEqual(source['source_archive'], ARCHIVE)
        line = int(source['source_row'])
        self.assertGreater(line, 0)
        archive = self.archive[line - 1]
        self.assertEqual(source['source_type'], archive['source'])
        url = archive['url']
        if archive['source'] == 'bing_news':
            url = parse_qs(urlsplit(url).query)['url'][0]
        self.assertEqual(source['source_doc'], url)
        self.assertNotIn(url, self.held_out)
        self.assertIn(source['source_field'], ('content', 'title'))
        text = archive[source['source_field']]
        start, end, left, right = (int(source[k]) for k in ('start', 'end', 'context_start', 'context_end'))
        self.assertTrue(0 <= left <= start < end <= right <= len(text))
        self.assertEqual(text[start:end], mention)
        self.assertEqual(text[left:right], source['context'])

    def test_new_out_of_kb_records_are_unlabeled_and_absent_from_full_catalog(self):
        names = {normalize_text(name) for entity in self.kb['entities']
                 for name in (entity['standard_name'], *entity['aliases'], *entity['historical_names'])}
        self.assertEqual(len(self.out), 10)
        self.assertEqual(len({r['mention'] for r in self.out}), 10)
        for row in self.out:
            self.check_excerpt(row['mention'], row)
            self.assertEqual((row['source_type'], row['source_field']), ('cninfo', 'content'))
            self.assertNotIn(normalize_text(row['mention']), names)
            self.assertEqual(row['annotation_status'], 'pending')
            for field in ('expected_status', 'expected_entity_id', 'reviewer_1', 'reviewer_2', 'annotation_note'):
                self.assertEqual(row[field], '')
        result = evaluate_mentions(self.out_text, self.kb)
        self.assertEqual((result['verified_count'], result['pending_count']), (0, 10))
        self.assertFalse(result['ready'])
        with self.assertRaisesRegex(ValueError, '版本'):
            evaluate_mentions(self.out_text, load_course_kb())

    def test_cross_document_pairs_have_distinct_sources_and_stay_out_of_scoring(self):
        official = json.loads(BENCHMARK_PATH.read_text(encoding='utf-8'))
        old_pairs = {frozenset((r['mention_a'], r['mention_b'])) for r in official}
        sources = [r['source_doc'] for r in self.out]
        self.assertGreaterEqual(len(self.pairs), 5)
        self.assertEqual(len({r['sample_id'] for r in self.pairs}), len(self.pairs))
        self.assertEqual(len({r['mention_b'] for r in self.pairs}), len(self.pairs))
        self.assertEqual(len(official), 116)
        for pair in self.pairs:
            self.assertEqual(pair['snapshot_version'], self.kb['snapshot_version'])
            self.assertEqual(pair['annotation_status'], 'pending')
            self.assertEqual((pair['annotator'], pair['annotation_note']), ('', ''))
            self.assertIsNone(pair['gold_same'])
            self.assertNotIn(frozenset((pair['mention_a'], pair['mention_b'])), old_pairs)
            self.assertTrue(any(pair['mention_a'] in e['aliases'] and pair['mention_b'] == e['standard_name']
                                for e in self.kb['entities']))
            for side in ('a', 'b'):
                source = pair['source_' + side]
                self.check_excerpt(pair['mention_' + side], source)
                sources.append(source['source_doc'])
        self.assertEqual(len(set(sources)), len(sources))
        pending = evaluate(self.pairs, self.kb)
        self.assertEqual(pending['labeled_count'], 0)
        self.assertEqual(pending['pending_count'], len(self.pairs))
        self.assertIsNone(pending['improved'])
