import unittest

from src.aligner_improved import align
from src.entity_extractor import extract_mentions


class CourseEntryTests(unittest.TestCase):
    def test_legacy_extract_and_align_accept_company_without_stock_code(self):
        company = {
            'entity_id': '914200001775644500',
            'standard_name': '三环集团有限公司',
            'security_code': None,
        }
        kb = {'entities': [company]}

        self.assertEqual(align(company['standard_name'], '', kb)['decision'], company['entity_id'])
        self.assertEqual(extract_mentions(company['standard_name'], kb)[0]['entity_id'], company['entity_id'])
