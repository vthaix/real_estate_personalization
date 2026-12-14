from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from real_estate_personalization.extraction.pipeline.candidate_detector import CandidateDetector
from real_estate_personalization.extraction.research.grouping import group_candidates
from real_estate_personalization.extraction.research.sol_batch import prepare, stage_results
from real_estate_personalization.extraction.research.splits import build_manifest

ROOT = Path(__file__).resolve().parents[1]
FIELDS = json.loads((ROOT / 'schemas' / 'fields.json').read_text(encoding='utf-8'))['fields']
POLICY = ROOT / 'schemas' / 'candidate_policy.json'


class ResearchPilotTests(unittest.TestCase):
    def test_decimal_and_covered_evidence_are_not_requeued(self):
        detector = CandidateDetector(POLICY, FIELDS)
        text = 'Giá chỉ 2,99 tỷ, Diện tích 60 m2, Số phòng ngủ : 4'
        self.assertIn('Giá chỉ 2,99 tỷ', [text[a:b] for a, b in detector.segments(text)])
        record = {'id': 'one', 'site': 'bds.com.vn', 'text': text}
        evidence = [{'field': 'price', 'start': text.index('2,99'), 'end': text.index(' tỷ') + 4},
                    {'field': 'area', 'start': text.index('60 m2'), 'end': text.index('60 m2') + 5}]
        found = detector.find(record, evidence)
        self.assertEqual(len(found), 3)
        self.assertEqual(found[-1]['text'], 'Số phòng ngủ : 4')
        self.assertTrue(all('hint_fields' not in item for item in found))
        self.assertNotIn('2,99', found[0]['residual_text'])
        self.assertNotIn('60 m2', found[1]['residual_text'])

    def test_unknown_language_still_enters_candidate_queue(self):
        detector = CandidateDetector(POLICY, FIELDS)
        record = {'id': 'new', 'site': 'bds.com.vn', 'text': 'Nhà có hồ bơi kính trên mái'}
        found = detector.find(record, [])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['residual_text'], record['text'])
        self.assertEqual(found[0]['reason_code'], 'uncovered_text')

    def test_long_unbroken_text_is_split_without_losing_characters(self):
        detector = CandidateDetector(POLICY, FIELDS)
        text = 'A' * 530
        spans = detector.segments(text)
        self.assertEqual(''.join(text[start:end] for start, end in spans), text)
        self.assertTrue(all(end - start <= detector.max_chars for start, end in spans))

    def test_punctuation_only_is_not_a_candidate(self):
        detector = CandidateDetector(POLICY, FIELDS)
        record = {'id': 'punctuation', 'site': 'unknown', 'text': 'Nhà đẹp. ... Tiện nghi'}
        found = detector.find(record, [])
        self.assertEqual([item['text'] for item in found], ['Nhà đẹp', 'Tiện nghi'])

    def test_grouping_only_uses_train_and_independent_sources(self):
        detector = CandidateDetector(POLICY, FIELDS)
        candidates = [detector.find({'id': source, 'site': 'bds.com.vn',
                                     'text': f'Số phòng ngủ : {value}'}, [])[0]
                      for source, value in [('a', 4), ('b', 5), ('holdout', 6)]]
        groups = group_candidates(candidates, {'a': 'train', 'b': 'train',
                                               'holdout': 'external_test'}, detector)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['source_count'], 2)
        self.assertEqual(groups[0]['candidate_count'], 2)

    def test_duplicate_listing_cannot_leak_into_train(self):
        records = [{'id': 'a', 'text': 'Same listing', 'site': 'bds.com.vn',
                    'url': 'https://bds.com.vn/a', 'dataset_version': 'sample'},
                   {'id': 'b', 'text': 'Same listing', 'site': 'radanhadat.vn',
                    'url': 'https://radanhadat.vn/b', 'dataset_version': 'sample'}]
        manifest = build_manifest(records)
        self.assertEqual({row['split'] for row in manifest}, {'external_test'})
        self.assertTrue(next(row for row in manifest if row['source_id'] == 'a')['excluded_from_learning'])

    def test_batch_results_are_staged_without_touching_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            groups = root / 'groups.jsonl'
            groups.write_text(json.dumps({'group_id': 'g1', 'hint_fields': ['bedroom'],
                                          'source_count': 2,
                                          'candidate_ids': ['c1'],
                                          'examples': [{'candidate_id': 'c1', 'text': 'Số phòng ngủ : 4'}]}) + '\n')
            requests = root / 'requests.jsonl'
            self.assertEqual(prepare(groups, requests, 1), 1)
            request = json.loads(requests.read_text())
            self.assertEqual(request['url'], '/v1/responses')
            results = root / 'results.jsonl'
            results.write_text(json.dumps({
                'custom_id': 'g1', 'response': {'status_code': 200, 'body': {
                    'usage': {'input_tokens': 100, 'output_tokens': 40},
                    'output': [{'content': [{'type': 'output_text', 'text': json.dumps({
                        'decision': 'PROPOSE', 'field': 'bedroom', 'keyword': 'phòng ngủ',
                        'values': [{'candidate_id': 'c1', 'value': '4'}],
                        'model_confidence': .95})}]}]}}}) + '\n')
            staged = root / 'staged.jsonl'
            self.assertEqual(stage_results(results, groups, staged),
                             {'valid': 1, 'needs_review': 0, 'api_error': 0})
            self.assertEqual(json.loads(staged.read_text())['usage']['input_tokens'], 100)


if __name__ == '__main__':
    unittest.main()
