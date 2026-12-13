import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.common import COURSE_KB_PATH, KB_PATH, load_course_kb
from src.entity_extractor import document_mentions, extract_mentions, process, read_documents
from src.mention_batch import resolve_row

ROOT = Path(__file__).resolve().parents[1]


class DocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kb = load_course_kb()

    def test_longest_span_wins_and_repeated_mentions_have_original_offsets(self):
        raw = '… 。' * 160 + '<em>通富微电</em>、通富微电、通富微电\n子股份有限公司'
        hits = extract_mentions(raw, self.kb)
        self.assertEqual([hit['mention'] for hit in hits],
                         ['通富微电', '通富微电', '通富微电\n子股份有限公司'])
        for hit in hits:
            self.assertEqual(hit['mention'], raw[hit['start']:hit['end']])
            self.assertIn(hit['mention'], hit['context'])
        self.assertEqual(len({hit['start'] for hit in hits}), 3)

    def test_no_partial_tickers_amounts_or_company_substrings(self):
        kb = json.loads(KB_PATH.read_text(encoding='utf-8'))
        text = '转账编号 90021567 已到账。收到 002156 元。证券代码 002156.SH。上海中微半导体股份有限公司。'
        self.assertEqual(extract_mentions(text, kb), [])
        self.assertEqual([hit['mention'] for hit in extract_mentions(
            '证券代码：002156；002156.SZ；股票代码为００２１５６。', kb
        )], ['002156', '002156.SZ', '００２１５６'])
        self.assertEqual(extract_mentions('明阳工业园、明阳智能、明阳智慧能源集团股\n份公司', self.kb), [])

    def test_ambiguous_span_yields_one_row_and_no_guessed_identifier(self):
        record = {'content': '三环集团披露公告。', 'source_doc': 'a', 'entity_code': '300408.SZ'}
        hits = extract_mentions(record['content'], self.kb)
        self.assertEqual(len(hits), 1)
        self.assertIsNone(hits[0]['entity_id'])
        rows = document_mentions([record], self.kb)
        self.assertTrue({'entity_id', 'stock_code', 'credit_code'}.isdisjoint(rows[0]))
        self.assertEqual(resolve_row(rows[0], self.kb)['status'], 'NEEDS_REVIEW')

    def test_relation_verb_separates_an_issuer_from_an_unknown_company(self):
        for verb in ('投资', '收购', '签约'):
            hits = extract_mentions(f'通富微电{verb}上海中微半导体股份有限公司。', self.kb)
            self.assertEqual([hit['mention'] for hit in hits], ['通富微电'])

    def test_investment_in_a_longer_company_name_is_not_a_relation(self):
        from src.knowledge import load_full_kb
        for kb in (self.kb, load_full_kb()):
            for suffix in ('', '管理', '发展', '控股', '集团', '（上海）', '基金管理'):
                with self.subTest(suffix=suffix):
                    text = f'通富微电投资{suffix}有限公司发布业绩公告。'
                    self.assertEqual(extract_mentions(text, kb), [])

    def test_clean_text_fallback_offsets_work_in_both_outputs(self):
        source = {'clean_text': '  <b>通富微电</b> ', 'title': '明阳电气'}
        doc, = process([source], self.kb)
        rows = document_mentions([source], self.kb)
        self.assertEqual([r['source_field'] for r in rows], ['clean_text', 'title'])
        self.assertEqual(doc['clean_text'], '通富微电 明阳电气')
        for record, hits in ((doc, doc['mentions']), (source, rows)):
            for hit in hits:
                self.assertEqual(record[hit['source_field']][hit['start']:hit['end']], hit['mention'])

    def test_dedup_preserves_sources_and_alignment_keeps_distinct_documents(self):
        raw = '<b>通富微电子股份有限公司</b>\u200b'
        records = [{'url': 'a', 'content': raw}, {'doc_id': 'b', 'content': raw}, {'url': 'trace', 'content': ''}]
        docs = process(records, self.kb)
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]['content'], raw)
        self.assertEqual(docs[0]['clean_text'], '通富微电子股份有限公司')
        self.assertEqual(docs[0]['duplicate_sources'][0]['source_doc'], 'b')
        rows = document_mentions(records, self.kb)
        self.assertEqual([r['source_doc'] for r in rows], ['a', 'b'])
        self.assertEqual(len({r['mention_id'] for r in rows}), 2)
        self.assertEqual(rows[0]['source_field'], 'content')

    def test_titles_distinguish_news_with_identical_boilerplate(self):
        records = [{'title': name, 'content': '未经授权，禁止转载。'} for name in ['通富微电', '明阳电气']]
        self.assertEqual(len(process(records, self.kb)), 2)
        rows = document_mentions(records, self.kb)
        self.assertEqual([row['source_field'] for row in rows], ['title', 'title'])
        self.assertEqual([row['start'] for row in rows], [0, 0])

    def test_repeated_ambiguous_mentions_use_their_own_sentence(self):
        rows = document_mentions([{'content': '三环集团注册地址在武汉市。三环集团注册地址在潮州市。'}], self.kb)
        self.assertEqual([resolve_row(row, self.kb)['entity_id'] for row in rows],
                         ['org-0003', 'org-0002'])

    def test_jsonl_and_fallbacks(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'docs.jsonl'
            path.write_text('{"title":"明阳电气"}\n{"clean_text":"通富微电"}\n', encoding='utf-8-sig')
            rows = document_mentions(read_documents(path), self.kb)
            self.assertEqual([r['source_field'] for r in rows], ['title', 'clean_text'])
            self.assertEqual([r['source_row'] for r in rows], [1, 2])
            path.write_text('{}\n{', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '第 2 行'):
                read_documents(path)

    def test_bad_documents_cannot_empty_an_existing_export(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'docs.jsonl'
            output = Path(directory) / 'old.jsonl'
            output.write_text('old', encoding='utf-8')
            for bad in (None, '', 'false', '{"content":42}', '{"url":"link", "content":""}',
                        '{"content":"通富微电","content":"三环集团"}', '{"content":"通富微电","x":NaN}',
                        r'{"content":"\ud800"}', '{"content":"通富微电","nested":' + '[' * 1200 + ']' * 1200 + '}'):
                with self.subTest(bad=bad):
                    if bad is not None:
                        path.write_text(bad, encoding='utf-8')
                    run = subprocess.run(
                        [sys.executable, '-B', '-m', 'src.entity_extractor', '--input', str(path),
                         '--output', str(output), '--kb', str(COURSE_KB_PATH)],
                        capture_output=True, cwd=ROOT, text=True,
                    )
                    self.assertNotEqual(run.returncode, 0)
                    self.assertNotIn('Traceback', run.stderr)
                    self.assertEqual(output.read_text(encoding='utf-8'), 'old')
        with self.assertRaises(ValueError):
            document_mentions([{'content': '没有命中'}], self.kb)

    def test_real_announcements_are_reproducible_and_resolve_to_one_entity(self):
        from demo.generate_announcements import make_examples

        rows = json.loads((ROOT / 'demo/announcements.json').read_text(encoding='utf-8'))
        self.assertEqual(rows, make_examples())
        self.assertEqual([r['mention'] for r in rows], ['通富微电', '通富微电子股份有限公司'])
        self.assertEqual({resolve_row(r, self.kb)['entity_id'] for r in rows}, {'org-0001'})
        self.assertEqual(len({r['source_doc'] for r in rows}), 2)
