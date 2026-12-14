from __future__ import annotations

import csv
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import real_estate_personalization.extraction.main as cli
from real_estate_personalization.extraction.agents.address_labeler import AddressLabeler, build_prompt
from real_estate_personalization.extraction.pipeline.evaluate import FIELDS, outcome, read_samples, score
from real_estate_personalization.extraction.pipeline.labeling import draw, label_samples, save, write_sample
from real_estate_personalization.extraction.pipeline.steps import Pipeline, StepError, StepRejected, StepSkipped

PROJECT = Path(__file__).resolve().parents[1]
GATES = {'min_coverage': {'province': 0.95, 'district': 0.9}, 'max_coverage_drop': 0.02,
         'max_precision_drop': 0.03, 'min_records_for_coverage': 3}


def listing(number: int, text: str | None = None) -> dict:
    text = text or (f'Bán nhà đường Lê Văn Sỹ, căn {number} Mua bán nhà riêng Hồ Chí Minh Quận Tân Bình Phường 14 Giá : 3 tỷ '
                    'Thông tin mô tả Nhà đẹp. Lưu tin Tìm kiếm theo từ khóa: Mua bán nhà đất Mua bán nhà đất Hồ Chí Minh '
                    'Mua bán nhà đất Quận Tân Bình Mua bán nhà đất Phường 14')
    return {'_id': {'$oid': f'id{number}'}, 'url': f'https://bds.com.vn/p{number}.html', 'text': text}


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


class StepTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for name in ('rules/modules', 'schemas'):
            shutil.copytree(PROJECT / name, self.root / name)
        self.checks(True)
        self.config = {'crawl': {'command': [sys.executable, '-c', 'pass'], 'directory': '.', 'timeout_minutes': 1},
                       'mongo': {'mongoexport': str(self.root / 'mongoexport'), 'uri': 'x', 'database': 'x', 'collection': 'x'},
                       'gates': GATES, 'warnings': {'max_unstructured_address_share': 0.2}, 'sample_size': 5}
        self.batch('data_01.json', [listing(n) for n in range(4)])

    def tearDown(self):
        self.temp.cleanup()

    def checks(self, good):
        (self.root / 'tests').mkdir(exist_ok=True)
        (self.root / 'tests/test_x.py').write_text(
            f'import unittest\nclass T(unittest.TestCase):\n    def test(self): self.assertTrue({good})\n')

    def batch(self, name, rows):
        path = self.root / 'data/batches' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')

    def mongo(self, rows, code=0):
        path = self.root / 'mongoexport'
        dump = self.root / 'dump.jsonl'
        dump.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')
        path.write_text(f'#!/bin/sh\ncat "{dump}"\nexit {code}\n')
        path.chmod(0o755)

    def run_steps(self, *names, run_id='one', **options):
        # A new object per step, as in separate Airflow tasks.
        return [Pipeline(self.root, self.config, run_id, log=lambda _: None).step(name, **options.get(name, {}))
                for name in names][-1]

    def publish(self, run_id='one', **options):
        return self.run_steps('test', 'streets', 'extract', 'check', 'publish', run_id=run_id, **options)

    def output(self, name='data_01'):
        return json.loads((self.root / f'data/output/{name}.structured.json').read_text())['records']

    def snapshot(self):
        return {str(path): path.read_bytes() for folder in ('output', 'candidates', 'admin', 'reports')
                for path in sorted((self.root / 'data' / folder).rglob('*')) if path.is_file()}

    def test_only_publish_changes_published_data(self):
        self.run_steps('test', 'streets', 'extract', 'check')
        self.assertEqual(self.snapshot(), {})
        self.run_steps('publish')
        self.assertEqual(self.output()[0]['structured']['district'], 'Tân Bình')
        self.assertIn('lê văn sỹ', json.loads((self.root / 'data/admin/streets.json').read_text())['streets']['79'])
        self.assertTrue((self.root / 'data/reports/latest.md').exists())

    def test_every_step_can_be_retried(self):
        for name in ('test', 'streets', 'extract', 'check', 'publish', 'sample'):
            self.run_steps(name)
            first = self.snapshot()
            self.run_steps(name)
            self.assertEqual(set(self.snapshot()), set(first))
        self.assertEqual(len(self.output()), 4)

    def test_publish_retry_after_interruption(self):
        self.run_steps('test', 'streets', 'extract', 'check')
        real = Pipeline._copy
        calls = []

        def broken(source, target):
            calls.append(target)
            if len(calls) == 2:
                raise OSError('disk full')
            real(source, target)
        with patch.object(Pipeline, '_copy', staticmethod(broken)), self.assertRaises(OSError):
            self.run_steps('publish')
        self.assertFalse((self.root / 'data/state/published.json').exists())
        self.run_steps('publish')
        self.assertEqual(json.loads((self.root / 'data/state/published.json').read_text())['run_id'], 'one')

    def test_steps_refuse_missing_or_invalidated_predecessors(self):
        for name in ('extract', 'check', 'publish'):
            with self.subTest(name), self.assertRaisesRegex(StepError, 'has not completed'):
                self.run_steps(name)
        self.run_steps('test', 'streets', 'extract', 'check')
        self.run_steps('extract')  # makes the earlier check invalid
        with self.assertRaisesRegex(StepError, "'check' has not completed"):
            self.run_steps('publish')

    def test_nothing_changed_is_skipped(self):
        self.publish()
        self.run_steps('streets', run_id='two')
        with self.assertRaises(StepSkipped):
            self.run_steps('extract', run_id='two')
        self.assertEqual(self.run_steps('extract', run_id='two', extract={'force': True})['batches'], {'data_01.json': 4})

    def test_changed_rules_need_the_test_step(self):
        self.publish()
        path = self.root / 'rules/modules/area.json'
        path.write_text(path.read_text() + '\n')
        self.run_steps('streets', run_id='two')
        with self.assertRaisesRegex(StepError, 'run the test step'):
            self.run_steps('extract', run_id='two')
        self.assertTrue(self.run_steps('extract', run_id='two', extract={'skip_tests': True})['batches'])
        self.checks(False)
        with self.assertRaisesRegex(StepError, 'Unit tests failed'):
            self.run_steps('test', run_id='two')

    def test_data_changed_between_steps_is_noticed(self):
        self.run_steps('test', 'streets')
        self.batch('data_02.json', [listing(9)])
        with self.assertRaisesRegex(StepError, 'run it again'):
            self.run_steps('extract')
        self.run_steps('streets', 'extract', 'check')
        self.batch('data_02.json', [listing(10)])
        with self.assertRaisesRegex(StepError, 'changed since extract'):
            self.run_steps('publish')

    def test_run_published_in_between_is_noticed(self):
        self.run_steps('test', 'streets', 'extract', 'check', run_id='slow')
        self.publish('fast')
        with self.assertRaisesRegex(StepError, 'Run fast was published'):
            self.run_steps('publish', run_id='slow')

    def test_bad_batch_is_rejected_and_published_data_kept(self):
        self.publish()
        before = self.snapshot()
        self.batch('data_01.json', [listing(n, 'Trang bảo trì, vui lòng quay lại sau') for n in range(4)])
        self.run_steps('streets', 'extract', run_id='two')
        with self.assertRaises(StepRejected):
            self.run_steps('check', run_id='two')
        with self.assertRaisesRegex(StepError, "'check' has not completed"):
            self.run_steps('publish', run_id='two')
        self.assertEqual(self.snapshot(), before)
        report = (self.root / 'data/runs/two/report.md').read_text()
        self.assertIn('coverage', report)
        self.assertEqual(self.run_steps('check', run_id='two', check={'accept': True})['status'], 'accepted')
        self.run_steps('publish', run_id='two')

    def test_precision_regression_is_rejected_but_new_labels_are_not(self):
        self.publish()
        path = write_sample(self.output(), 'data_01', self.root / 'data/labeled', 5)
        items = read_csv(path)
        for item in items:
            item.update(true_province='Hồ Chí Minh', true_district='Tân Bình', true_ward='99', labeler='human')
        save(path, items)
        self.run_steps('streets', 'extract', 'check', run_id='two', extract={'force': True})
        wrong = listing(0)['text'].replace('Quận Tân Bình', 'Quận 7').replace('Phường 14', 'Tân Phong')
        self.batch('data_01.json', [listing(n, wrong) for n in range(4)])
        self.run_steps('streets', 'extract', run_id='three')
        with self.assertRaises(StepRejected):
            self.run_steps('check', run_id='three')
        self.assertIn('Precision of district', (self.root / 'data/runs/three/report.md').read_text())

    def test_export_keeps_only_new_listings_and_retry_adds_nothing(self):
        self.mongo([listing(0), listing(9), listing(9), listing(8, ' ')])
        result = self.run_steps('export')
        self.assertEqual((result['listings'], result['new']), (4, 1))
        self.assertIsNone(self.run_steps('export')['batch'])
        self.publish()
        name = result['batch'].removesuffix('.json')
        self.assertEqual([row['id'] for row in self.output(name)], ['id9'])
        self.assertEqual(len(self.run_steps('sample')['sheets']), 1)
        self.assertEqual(self.run_steps('sample')['sheets'], [])

    def test_failed_crawl_or_export(self):
        self.config['crawl']['command'] = [sys.executable, '-c', 'raise SystemExit(3)']
        with self.assertRaisesRegex(StepError, 'exited with 3'):
            self.run_steps('crawl')
        self.mongo([], code=1)
        with self.assertRaisesRegex(StepError, 'mongoexport failed'):
            self.run_steps('export')
        self.assertFalse((self.root / 'data/state/pipeline.lock').exists())
        self.assertIsNone(Pipeline(self.root, self.config, 'one').status()['steps']['crawl'])

    def test_lock_and_airflow_run_id(self):
        lock = self.root / 'data/state/pipeline.lock'
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(str(os.getpid()))
        with self.assertRaisesRegex(StepError, 'running'):
            self.run_steps('streets')
        lock.write_text('999999')
        result = self.run_steps('streets', run_id='scheduled__2026-11-24T02:00:00+00:00')
        self.assertEqual(result['run_id'], 'scheduled__2026-11-24T02-00-00-00-00')
        for bad in ('', '..', '/'):
            with self.assertRaises(StepError):
                Pipeline(self.root, self.config, bad)


class CommandTests(unittest.TestCase):
    def test_exit_codes_and_json_line(self):
        for error, code in ((StepError('x'), 1), (StepRejected('x'), 2), (StepSkipped('x'), 99)):
            out = StringIO()
            with patch.object(Pipeline, 'step', side_effect=error), redirect_stdout(out), self.assertRaises(SystemExit) as stop:
                cli.main(['step', 'streets'])
            self.assertEqual(stop.exception.code, code)
            self.assertEqual(json.loads(out.getvalue().splitlines()[-1])['step'], 'streets')
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as stop:
            cli.main(['step', 'publish', '--accept'])
        self.assertEqual(stop.exception.code, 2)


class EvaluateTests(unittest.TestCase):
    def test_outcomes(self):
        self.assertEqual(outcome('district', 'Quận 7', '7'), 'tp')
        self.assertEqual(outcome('ward', 'Phường Hoà Quý', 'Hòa Quý'), 'tp')
        self.assertEqual(outcome('street', 'đường DT 446|TL 446', 'ĐT 446'), 'tp')
        self.assertEqual(outcome('house_number', '05', '5'), 'tp')
        self.assertEqual(outcome('street', '-', 'Lê Lợi'), 'fp')
        self.assertEqual(outcome('street', 'Lê Lợi', None), 'fn')
        self.assertEqual(outcome('street', '-', None), 'tn')
        self.assertIsNone(outcome('street', '?', 'Lê Lợi'))

    def test_wrong_value_hurts_precision_and_recall_and_weights_apply(self):
        base = {f'true_{field}': '-' for field in FIELDS}
        rows = [{**base, 'id': 'a', 'stratum': 'x', 'weight': '3', 'true_street': 'A B', 'labeler': 'human'},
                {**base, 'id': 'b', 'stratum': 'y', 'weight': '1', 'true_street': 'C D', 'labeler': 'human'}]
        result = score(rows, {'a': {'street': 'A B'}, 'b': {'street': 'X Y'}})['fields']['street']
        self.assertEqual(result['sample']['precision'], 0.5)
        self.assertEqual((result['weighted']['precision'], result['weighted']['recall']), (0.75, 0.75))

    def test_ward_of_a_wrong_district_is_wrong(self):
        row = {**{f'true_{field}': '-' for field in FIELDS}, 'id': 'a', 'true_district': '6', 'true_ward': '?'}
        self.assertEqual(score([row], {'a': {'district': 'Bình Tân', 'ward': 'An Lạc'}})['fields']['ward']['counts'], {'wrong': 1})


class LabelingTests(unittest.TestCase):
    def rows(self, count):
        return [{'id': str(n), 'raw_text': f'tin {n}', 'source': {'url': 'https://bds.com.vn/x'},
                 'structured': {'alley': 'Hẻm 1'} if n < 5 else {}, 'validation': {'errors': [], 'warnings': []}}
                for n in range(count)]

    def test_rare_strata_are_included_and_weights_restore_the_population(self):
        items = draw(self.rows(500), 50)
        self.assertEqual(sum(item['stratum'] == 'alley' for item in items), 5)
        self.assertAlmostEqual(sum(item['weight'] for item in items), 500)

    def test_sheet_is_never_overwritten_and_listings_are_sampled_once(self):
        with tempfile.TemporaryDirectory() as directory:
            first = write_sample(self.rows(30), 'b', Path(directory), 10)
            body = first.read_bytes()
            self.assertIsNone(write_sample(self.rows(30), 'b', Path(directory), 10))
            write_sample(self.rows(30), 'b', Path(directory), 12)
            self.assertEqual(first.read_bytes(), body)
            ids = [row["id"] for path in Path(directory).glob("*.csv") for row in read_csv(path)]
            self.assertEqual(len(ids), len(set(ids)))

    def test_labeler_fills_only_empty_rows_and_resumes_after_error(self):
        class Fake:
            name = 'llm:fake'
            calls = 0

            def label(self, text):
                self.calls += 1
                if self.calls == 2:
                    raise RuntimeError('quota')
                return {field: '-' for field in FIELDS}
        with tempfile.TemporaryDirectory() as directory:
            path = write_sample(self.rows(8), 'b', Path(directory), 4)
            items = read_csv(path)
            items[0].update(true_street='Lê Lợi', labeler='human')
            save(path, items)
            fake = Fake()
            self.assertIn('quota', label_samples(Path(directory), {}, fake)['error'])
            self.assertEqual(label_samples(Path(directory), {}, fake), {'labelled': 2, 'error': None})
            rows = read_samples(Path(directory))
            self.assertEqual(sorted(row['labeler'] for row in rows), ['human'] + ['llm:fake'] * 3)
            self.assertEqual([row['true_street'] for row in rows if row['labeler'] == 'human'], ['Lê Lợi'])

    def test_prompt_contains_no_prediction_and_bad_answers_are_refused(self):
        self.assertNotIn('pred_', build_prompt('Bán nhà'))
        labeler = AddressLabeler('copilot')
        with patch('agents.address_labeler.run_copilot', return_value={'province': 'Hà Nội'}), self.assertRaises(ValueError):
            labeler.label('x')


if __name__ == '__main__':
    unittest.main()
