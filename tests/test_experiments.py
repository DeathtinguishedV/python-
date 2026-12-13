import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.experiments import run_experiment
from src.mention_evaluation import evaluate_mentions
from tests.test_mention_evaluation import SNAPSHOT, as_csv, verified_fixture


def experiment_set():
    rows = verified_fixture()
    # 两个候选，一个可由人工核验的真值，一条冲突和一条额外待审记录。
    rows[0]['mention'] = '联合公司'
    rows[21]['stock_code'] = '999999.SZ'
    rows.append(dict(rows[22], annotation_status='pending', mention_id='pending'))
    return as_csv(rows)


class ExperimentsTests(unittest.TestCase):
    def test_unready_input_does_not_load_models_or_generate_scores(self):
        rows = verified_fixture()
        rows[0]['annotation_status'] = 'pending'
        report = run_experiment(as_csv(rows), SNAPSHOT, llm_file=Path('missing.gguf'))
        self.assertFalse(report['official']['ready'])
        self.assertIsNone(report['ranking'])
        rows[0].update(annotation_status='verified', reviewer_2=rows[0]['reviewer_1'])
        with self.assertRaisesRegex(ValueError, '两位不同'):
            run_experiment(as_csv(rows), SNAPSHOT)

    def test_disabled_by_default_even_with_verified_rows(self):
        text = experiment_set()
        report = run_experiment(text, SNAPSHOT)
        self.assertIsNone(report['ranking'])
        self.assertEqual(report['official'], evaluate_mentions(text, SNAPSHOT))

    def test_local_model_can_only_suggest_ids_without_touching_official_results(self):
        text = experiment_set()
        backend = Mock()
        responses = [{'decision': 'org-1'}, {'decision': 'org-2'}, {}, {'decision': None},
                     {'decision': ''}, {'decision': 'org-3'}, {'decision': ['org-1']},
                     {'decision': '000001.SZ'}, ['org-2'], {'decision': 'NIL'}]
        backend.return_value.create_chat_completion.side_effect = [
            {'choices': [{'message': {'content': json.dumps(item)}}], 'usage': {'total_tokens': 5}}
            for item in responses
        ]
        with TemporaryDirectory() as temp, patch.dict(sys.modules, {'llama_cpp': SimpleNamespace(Llama=backend)}):
            path = Path(temp) / 'fixture.gguf'
            path.touch()
            report = run_experiment(text, SNAPSHOT, llm_file=path)
        self.assertEqual(report['official'], evaluate_mentions(text, SNAPSHOT))
        ranking = report['ranking']
        self.assertEqual((ranking['hits'], ranking['wrong'], ranking['abstained']), (1, 1, 8))
        self.assertEqual((ranking['calls'], ranking['total_tokens']), (10, 50))
        self.assertNotIn('test-22', [row['mention_id'] for row in ranking['cases']])
        self.assertEqual(ranking['cases'][0]['feedback']['annotation_note'], '合成测试标注')
        self.assertNotIn('合成测试标注', str(backend.return_value.create_chat_completion.call_args_list))

    def test_local_vectors_load_offline_and_abstain_on_ties(self):
        model = Mock()
        model.return_value.encode.side_effect = [
            [[1., 0.], [1., 0.], [0., 1.]],
            *([[[1., 0.], [1., 0.], [1., 0.]]] * 9),
        ]
        with TemporaryDirectory() as temp, patch.dict(sys.modules, {
            'sentence_transformers': SimpleNamespace(SentenceTransformer=model)
        }):
            ranking = run_experiment(experiment_set(), SNAPSHOT, embedding_dir=Path(temp))['ranking']
        self.assertTrue(model.call_args.kwargs['local_files_only'])
        self.assertEqual((ranking['hits'], ranking['wrong'], ranking['abstained']), (1, 0, 9))
        self.assertEqual((ranking['calls'], ranking['encoded_texts']), (10, 30))
        self.assertIsNone(ranking['total_tokens'])
        self.assertGreaterEqual(ranking['elapsed_seconds'], 0.)

    def test_cli_keeps_input_and_exports_readiness(self):
        with TemporaryDirectory() as temp:
            src, dst = Path(temp) / 'test.csv', Path(temp) / 'report.json'
            text = as_csv(verified_fixture()[:5])
            src.write_bytes(text.encode())
            cmd = [sys.executable, '-B', '-m', 'src.experiments', '--input', str(src), '--output']
            self.assertNotEqual(subprocess.run([*cmd, str(src)], capture_output=True).returncode, 0)
            self.assertEqual(src.read_bytes(), text.encode())
            src.write_bytes(text.replace('verified', 'pending').encode())
            subprocess.run([*cmd, str(dst)], check=True, capture_output=True)
            self.assertIsNone(json.loads(dst.read_bytes())['ranking'])

    def test_report_cannot_replace_full_kb_or_registry(self):
        import os
        with TemporaryDirectory() as temp:
            data = Path(temp) / 'data'
            data.mkdir()
            (data / 'course_reference_kb.json').write_text(json.dumps(SNAPSHOT), encoding='utf-8')
            for name in ('reference_kb.json', 'identity_registry.json'):
                target = data / name
                target.write_bytes(b'original')
                run = subprocess.run([sys.executable, '-m', 'src.experiments', '--output', str(target)],
                                     env={**os.environ, 'FIN_ENTITY_HOME': temp}, text=True, capture_output=True)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn('覆盖', run.stderr)
                self.assertEqual(target.read_bytes(), b'original')
