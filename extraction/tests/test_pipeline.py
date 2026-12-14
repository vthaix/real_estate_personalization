from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import real_estate_personalization.extraction.main as cli
from real_estate_personalization.extraction.agents.raw_rule_proposer import RawRuleProposer
from real_estate_personalization.extraction.agents.copilot_rule_proposer import CopilotRuleProposer
from real_estate_personalization.extraction.pipeline.annotate import annotate
from real_estate_personalization.extraction.pipeline.learn import learn_queue, promote_queue
from real_estate_personalization.extraction.pipeline.learn_raw import learn_raw_file
from real_estate_personalization.extraction.pipeline.run import extract_file

PROJECT = Path(__file__).resolve().parents[1]


class FakeGatekeeper:
    def decide(self, candidate, fields):
        if 'mặt trước' in candidate['text']:
            value = '4' if '4m' in candidate['text'] else '5'
            return {'decision': 'ACCEPT', 'field': 'frontage_width', 'keyword': 'mặt trước',
                    'value': value, 'normalizer': 'float', 'confidence': 0.96}
        return {'decision': 'REJECT', 'reason': 'No safe rule'}


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        shutil.copytree(PROJECT / 'rules' / 'modules', self.root / 'rules' / 'modules')
        shutil.copytree(PROJECT / 'schemas', self.root / 'schemas')
        # Tests start from the original module rules, independent of rules learned by real runs.
        for path in (self.root / 'rules' / 'modules').glob('*.json'):
            if path.name.startswith('_'):
                continue
            module = json.loads(path.read_text(encoding='utf-8'))
            original = [rule for rule in module['rules'] if 'created_at' not in rule]
            if len(original) != len(module['rules']):
                module['rules'] = original
                module['version'] = 1
                path.write_text(json.dumps(module, ensure_ascii=False), encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def write_input(self, records):
        path = self.root / 'input.json'
        path.write_text(json.dumps(records, ensure_ascii=False), encoding='utf-8')
        return path

    def test_extracts_sample_and_keeps_unknown_candidates(self):
        source = self.write_input([{
            'id': 'sample',
            'text': ('Bán nhà 3 lầu đường Lê Lợi, diện tích 72m2, ngang 4.5m, '
                     'dài 16m, gồm 3 phòng ngủ, 4 phòng tắm, hướng Đông Nam. '
                     'Nhà có sổ hồng riêng, giá 6 tỷ 850 triệu.')
        }])
        summary = extract_file(source, self.root)
        rows = json.loads(Path(summary['output']).read_text())['records']
        values = rows[0]['structured']
        self.assertEqual(values['price'], 6_850_000_000)
        self.assertEqual(values['area'], 72)
        self.assertEqual(values['frontage_width'], 4.5)
        self.assertEqual(values['direction'], 'Đông Nam')
        self.assertEqual(rows[0]['status'], 'partial')
        self.assertTrue(rows[0]['candidate_ids'])
        self.assertNotIn('learned_rules', summary)
        queued = [json.loads(line) for line in Path(summary['candidates']).read_text().splitlines()]
        self.assertTrue(all(item['conf'] == 0.0 for item in queued))

    def test_old_detector_queue_is_archived_before_new_extraction(self):
        source = self.write_input([{'id': 'a', 'text': 'Nhà có hồ bơi kính trên mái'}])
        first = extract_file(source, self.root)
        path = Path(first['candidates'])
        row = json.loads(path.read_text().splitlines()[0])
        row['detector_version'] = 'pilot-3'
        row['status'] = 'rejected'
        path.write_text(json.dumps(row, ensure_ascii=False) + '\n')
        extract_file(source, self.root)
        current = json.loads(path.read_text().splitlines()[0])
        archived = json.loads((path.parent / 'archive/previous_detectors.jsonl').read_text().splitlines()[0])
        self.assertEqual(current['status'], 'pending')
        self.assertEqual(current['detector_version'], 'residual-v1')
        self.assertEqual(archived['status'], 'rejected')

    def test_deposit_is_not_price(self):
        source = self.write_input([{'id': 'a', 'text': 'Cọc 180 triệu, giá bán 5 tỷ'}])
        summary = extract_file(source, self.root)
        values = json.loads(Path(summary['output']).read_text())['records'][0]['structured']
        self.assertEqual(values['deposit'], 180_000_000)
        self.assertEqual(values['price'], 5_000_000_000)

    def test_address_rules_keep_components_and_avoid_nearby_address(self):
        source = self.write_input([
            {'id': 'header', 'text': ('Mua bán nhà mặt phố Hải Phòng Huyện An Dương '
                                      'Xã Nam Sơn Diện tích : 60 m2. Đường trước nhà rộng 5m.')},
            {'id': 'address', 'text': ('Bán nhà tại số nhà 22, Đường Nguyễn Trãi, '
                                       'Phường Bến Thành, Quận 1.')},
            {'id': 'nearby', 'text': 'Nhà bên cạnh số nhà 47, cách đường QL6 5km.'},
            {'id': 'numbered_address', 'text': 'Bán nhà tại 86, Đường Tản Đà, Phường 5 Giá : 5 tỷ.'},
            {'id': 'route_number', 'text': 'Lô đất gần HL 612, đường tạo lực; Đường số 1, Đường số 8.'},
        ])
        rows = json.loads(Path(extract_file(source, self.root)['output']).read_text())['records']
        self.assertEqual(rows[0]['structured']['district'], 'An Dương')
        self.assertEqual(rows[0]['structured']['ward'], 'Nam Sơn')
        self.assertNotIn('street', rows[0]['structured'])
        self.assertEqual(rows[1]['structured']['house_number'], '22')
        self.assertEqual(rows[1]['structured']['street'], 'Nguyễn Trãi')
        self.assertNotIn('house_number', rows[2]['structured'])
        self.assertNotIn('street', rows[2]['structured'])
        self.assertEqual(rows[3]['structured']['house_number'], '86')
        self.assertEqual(rows[3]['structured']['street'], 'Tản Đà')
        self.assertEqual(rows[3]['structured']['ward'], '5')
        self.assertNotIn('house_number', rows[4]['structured'])

    def test_basic_labels_and_abbreviations_use_their_own_values(self):
        source = self.write_input([
            {'id': 'labels', 'text': ('Diện tích : 105 m2 Mã tin : 603518 '
                                     'Số phòng ngủ : 4 Số toilet : 6 Tầng : 4')},
            {'id': 'short', 'text': 'DT 60m2 x4T, 4PN, 5WC, MT 4m, đường 5m, SHR'},
            {'id': 'nvs', 'text': '2NVS, PN: 3, WC: 2'},
            {'id': 'route', 'text': 'Nằm trên đường DT743C, diện tích 450m2'},
        ])
        rows = json.loads(Path(extract_file(source, self.root)['output']).read_text())['records']
        self.assertEqual({key: rows[0]['structured'].get(key) for key in
                          ('area', 'bedroom', 'bathroom', 'floor_count')},
                         {'area': 105.0, 'bedroom': 4, 'bathroom': 6, 'floor_count': 4})
        self.assertEqual({key: rows[1]['structured'].get(key) for key in
                          ('area', 'bedroom', 'bathroom', 'floor_count',
                           'frontage_width', 'road_width', 'legal_status')},
                         {'area': 60.0, 'bedroom': 4, 'bathroom': 5, 'floor_count': 4,
                          'frontage_width': 4.0, 'road_width': 5.0, 'legal_status': 'SHR'})
        self.assertEqual(rows[2]['structured']['bathroom'], 2)
        self.assertEqual(rows[2]['structured']['bedroom'], 3)
        self.assertEqual(rows[3]['structured']['area'], 450.0)
        self.assertNotIn('frontage_width', rows[3]['structured'])

    def test_explicit_dimensions_and_road_width_survive_precision_rules(self):
        source = self.write_input([
            {'id': 'lot', 'text': 'Diện tích 4 x 12m, mặt tiền đường Kim Châm rộng 7m.'},
            {'id': 'plot', 'text': 'Đất nền 5*27m, nền đất rộng 37,8m, dài 57,8m.'},
            {'id': 'front', 'text': 'Mặt tiền rộng 5,5m, đường bê tông rộng 6m.'},
            {'id': 'not-road', 'text': 'Khu vườn rộng 180,1m² và mặt tiền đường DT741.'},
            {'id': 'area-and-width', 'text': 'Diện tích: 12.3x14.2=175.5m2.'},
        ])
        rows = json.loads(Path(extract_file(source, self.root)['output']).read_text())['records']
        self.assertEqual(rows[0]['structured']['frontage_width'], 4.0)
        self.assertEqual(rows[0]['structured']['road_width'], 7.0)
        self.assertEqual(rows[1]['structured']['frontage_width'], 5.0)
        self.assertEqual(rows[2]['structured']['frontage_width'], 5.5)
        self.assertEqual(rows[2]['structured']['road_width'], 6.0)
        self.assertNotIn('frontage_width', rows[3]['structured'])
        self.assertNotIn('road_width', rows[3]['structured'])
        self.assertEqual(rows[4]['structured']['area'], 175.5)
        self.assertEqual(rows[4]['structured']['frontage_width'], 12.3)

    def test_toilet_count_written_as_number_ve_sinh(self):
        source = self.write_input([{'id': 'a', 'text': 'Nhà có 3 phòng ngủ, 2 vệ sinh.'}])
        row = json.loads(Path(extract_file(source, self.root)['output']).read_text())['records'][0]
        self.assertEqual(row['structured']['bathroom'], 2)

    def test_money_conversion_comes_from_json_module(self):
        module_path = self.root / 'rules' / 'modules' / 'price.json'
        module = json.loads(module_path.read_text(encoding='utf-8'))
        module['normalizers']['unit_sum']['unit_multipliers']['triệu'] = 2_000_000
        module_path.write_text(json.dumps(module, ensure_ascii=False), encoding='utf-8')
        source = self.write_input([{'id': 'a', 'text': 'Giá 3 triệu'}])
        summary = extract_file(source, self.root)
        values = json.loads(Path(summary['output']).read_text())['records'][0]['structured']
        self.assertEqual(values['price'], 6_000_000)

    def test_area_regex_comes_from_json_module(self):
        module_path = self.root / 'rules' / 'modules' / 'area.json'
        module = json.loads(module_path.read_text(encoding='utf-8'))
        module['rules'][0]['regex'] = r'(\d+)\s*cm2\b'
        module_path.write_text(json.dumps(module, ensure_ascii=False), encoding='utf-8')
        source = self.write_input([{'id': 'a', 'text': 'Diện tích 72m2, diện tích 7200cm2'}])
        summary = extract_file(source, self.root)
        values = json.loads(Path(summary['output']).read_text())['records'][0]['structured']
        self.assertEqual(values['area'], 7200)

    def test_selection_and_context_policy_come_from_json(self):
        area_path = self.root / 'rules' / 'modules' / 'area.json'
        area = json.loads(area_path.read_text(encoding='utf-8'))
        area['policy']['selection'] = 'last'
        area_path.write_text(json.dumps(area, ensure_ascii=False), encoding='utf-8')
        price_path = self.root / 'rules' / 'modules' / 'price.json'
        price = json.loads(price_path.read_text(encoding='utf-8'))
        price['policy']['context']['require_any'] = ['giá']
        price_path.write_text(json.dumps(price, ensure_ascii=False), encoding='utf-8')
        source = self.write_input([{'id': 'a', 'text': '10m2, 20m2, 5 tỷ'}])
        summary = extract_file(source, self.root)
        values = json.loads(Path(summary['output']).read_text())['records'][0]['structured']
        self.assertEqual(values['area'], 20)
        self.assertNotIn('price', values)

    def test_promotes_only_after_independent_evidence_and_reuses_rule(self):
        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'},
                                   {'id': 'b', 'text': 'mặt trước 5m'}])
        before = extract_file(source, self.root)
        self.assertNotIn('frontage_width', json.loads(Path(before['output']).read_text())['records'][0]['structured'])
        learned = learn_queue(self.root, gatekeeper=FakeGatekeeper(), min_confidence=0.60)
        self.assertEqual(learned['learned_rules'], 1)
        summary = extract_file(source, self.root)
        rows = json.loads(Path(summary['output']).read_text())['records']
        self.assertEqual([row['structured']['frontage_width'] for row in rows], [4, 5])
        module = json.loads((self.root / 'rules/modules/frontage_width.json').read_text())
        learned_rules = [rule for rule in module['rules'] if 'created_at' in rule]
        self.assertEqual(len(learned_rules), 1)
        again = extract_file(source, self.root)
        self.assertEqual(again['pending_candidates'], 0)
        self.assertEqual(len(json.loads((self.root / 'rules/modules/frontage_width.json').read_text())['rules']),
                         len(module['rules']))

    def test_one_source_cannot_promote(self):
        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'}])
        extract_file(source, self.root)
        summary = learn_queue(self.root, gatekeeper=FakeGatekeeper())
        self.assertEqual(summary['learned_rules'], 0)
        self.assertEqual(summary['pending_candidates'], 1)

    def test_review_limit_resumes_scored_candidates(self):
        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'},
                                   {'id': 'b', 'text': 'mặt trước 5m'}])
        extract_file(source, self.root)
        first = learn_queue(self.root, gatekeeper=FakeGatekeeper(), max_reviews=1,
                            min_confidence=0.60)
        self.assertEqual(first['reviewed_candidates'], 1)
        self.assertEqual(first['learned_rules'], 0)
        queued = [json.loads(line) for line in Path(first['candidates']).read_text().splitlines()]
        self.assertEqual(sum(bool(item.get('proposal')) for item in queued), 1)
        second = learn_queue(self.root, gatekeeper=FakeGatekeeper(), max_reviews=1,
                             min_confidence=0.60)
        self.assertEqual(second['reviewed_candidates'], 1)
        self.assertEqual(second['learned_rules'], 1)

    def test_review_records_confidence_and_promote_is_separate(self):
        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'},
                                   {'id': 'b', 'text': 'mặt trước 5m'}])
        extract_file(source, self.root)
        reviewed = learn_queue(self.root, gatekeeper=FakeGatekeeper(), promote=False)
        self.assertEqual(reviewed['reviewed_candidates'], 2)
        self.assertEqual(reviewed['learned_rules'], 0)
        queued = [json.loads(line) for line in Path(reviewed['candidates']).read_text().splitlines()]
        self.assertTrue(all('confidence' not in item['llm_decision'] for item in queued))
        self.assertEqual([item['conf'] for item in queued], [0.60, 0.60])
        self.assertTrue(all(item['score_evidence']['independent_sources'] == 2 for item in queued))
        self.assertTrue(all(item['proposal'] for item in queued))
        self.assertFalse(any('created_at' in rule for rule in
                             json.loads((self.root / 'rules/modules/frontage_width.json').read_text())['rules']))
        promoted = promote_queue(self.root, min_confidence=0.60)
        self.assertEqual(promoted['learned_rules'], 1)
        self.assertEqual(promoted['pending_proposals'], 0)

    def test_invalid_llm_decision_is_visible_for_review(self):
        class InvalidGatekeeper:
            def decide(self, candidate, fields):
                return {'decision': 'ACCEPT', 'field': 'missing_field', 'keyword': 'mặt trước',
                        'value': '4', 'normalizer': 'float', 'confidence': 0.99}
        extract_file(self.write_input([{'id': 'a', 'text': 'mặt trước 4m'}]), self.root)
        summary = learn_queue(self.root, gatekeeper=InvalidGatekeeper(), promote=False)
        queued = [json.loads(line) for line in Path(summary['candidates']).read_text().splitlines()]
        self.assertEqual(queued[0]['status'], 'needs_review')
        self.assertNotIn('confidence', queued[0]['llm_decision'])
        self.assertEqual(queued[0]['conf'], 0.0)

    def test_context_value_cannot_raise_candidate_confidence(self):
        class ContextOnly:
            def decide(self, candidate, fields):
                return {'decision': 'ACCEPT', 'field': 'area', 'keyword': 'Diện tích',
                        'value': '100 m2', 'normalizer': 'float', 'confidence': 0.95}
        source = self.write_input([{'id': 'a', 'text': 'Bán nhà xã hội, gần khu công nghiệp. Diện tích: 100 m2'}])
        extract_file(source, self.root)
        path = self.root / 'data/candidates/candidates.jsonl'
        queued = [json.loads(line) for line in path.read_text().splitlines()]
        target = next(item for item in queued if 'nhà xã hội' in item['text'])
        target['context'] = target['text'] + ' Diện tích: 100 m2'
        path.write_text(''.join(json.dumps(item, ensure_ascii=False) + '\n' for item in queued))
        learn_queue(self.root, gatekeeper=ContextOnly(), promote=False, max_reviews=1)
        reviewed = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual(reviewed[0]['status'], 'needs_review')
        self.assertEqual(reviewed[0]['conf'], 0.0)

    def test_duplicate_source_does_not_increase_group_confidence(self):
        from real_estate_personalization.extraction.agents.rule_learning_agent import RuleLearningAgent
        from real_estate_personalization.extraction.memory.rule_memory import RuleMemory
        fields = json.loads((self.root / 'schemas/fields.json').read_text())['fields']
        policy = json.loads((self.root / 'schemas/confidence_policy.json').read_text())
        learner = RuleLearningAgent(RuleMemory(self.root / 'rules/modules', fields), fields,
                                    confidence_policy=policy)
        def item(candidate_id, source_id, value):
            return {'candidate_id': candidate_id, 'source_id': source_id,
                    'text': f'mặt trước {value}m', 'status': 'pending',
                    'proposal': {'decision': 'ACCEPT', 'field': 'frontage_width',
                                 'keyword': 'mặt trước', 'value': value,
                                 'normalizer': 'float'}}
        candidates = [item('a', 'source-a', '4'), item('b', 'source-a', '4')]
        learner.update_confidence(candidates)
        self.assertEqual([row['conf'] for row in candidates], [0.48, 0.48])
        candidates.append(item('c', 'source-b', '5'))
        learner.update_confidence(candidates)
        self.assertEqual([row['conf'] for row in candidates], [0.60, 0.60, 0.60])
        self.assertEqual(candidates[0]['score_evidence']['independent_sources'], 2)
        candidates.extend(item(str(index), f'source-{index}', str(index)) for index in range(6, 10))
        learner.update_confidence(candidates)
        self.assertTrue(all(row['conf'] == 0.95 for row in candidates))
        self.assertEqual(candidates[0]['score_evidence']['independent_sources'], 6)

    def test_invalid_proposal_does_not_repeat_on_next_batch(self):
        class InvalidGatekeeper:
            def decide(self, candidate, fields):
                return {'decision': 'ACCEPT', 'field': 'missing_field', 'keyword': 'mặt trước',
                        'value': '4', 'normalizer': 'float', 'confidence': 1.0}

        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'}])
        extract_file(source, self.root)
        first = learn_queue(self.root, gatekeeper=InvalidGatekeeper(), max_reviews=1)
        self.assertEqual(first['reviewed_candidates'], 1)
        second = learn_queue(self.root, gatekeeper=InvalidGatekeeper(), max_reviews=1)
        self.assertEqual(second['reviewed_candidates'], 0)
        queued = [json.loads(line) for line in Path(second['candidates']).read_text().splitlines()]
        self.assertEqual(queued[0]['status'], 'needs_review')

    def test_retry_needs_review_uses_new_decision(self):
        class InvalidGatekeeper:
            def decide(self, candidate, fields):
                return {'decision': 'ACCEPT', 'field': 'area', 'keyword': 'Diện tích',
                        'value': '100 m2', 'normalizer': 'float'}
        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'}])
        extract_file(source, self.root)
        learn_queue(self.root, gatekeeper=InvalidGatekeeper(), promote=False)
        result = learn_queue(self.root, gatekeeper=FakeGatekeeper(), promote=False,
                             retry_needs_review=True, max_reviews=1)
        self.assertEqual(result['reviewed_candidates'], 1)
        queued = [json.loads(line) for line in Path(result['candidates']).read_text().splitlines()]
        self.assertEqual(queued[0]['status'], 'pending')
        self.assertEqual(queued[0]['conf'], 0.48)

    def test_learning_value_pattern_comes_from_json(self):
        defaults_path = self.root / 'rules' / 'modules' / '_defaults.json'
        defaults = json.loads(defaults_path.read_text(encoding='utf-8'))
        defaults['learning']['value_patterns']['float'] = r'\d{2}'
        defaults_path.write_text(json.dumps(defaults), encoding='utf-8')
        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'},
                                   {'id': 'b', 'text': 'mặt trước 5m'}])
        extract_file(source, self.root)
        summary = learn_queue(self.root, gatekeeper=FakeGatekeeper())
        self.assertEqual(summary['learned_rules'], 0)

    def test_llm_failure_preserves_queue(self):
        class Broken:
            def decide(self, candidate, fields):
                raise ConnectionError('offline')
        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'}])
        extract_file(source, self.root)
        summary = learn_queue(self.root, gatekeeper=Broken())
        self.assertEqual(len(summary['llm_errors']), 1)
        self.assertEqual(summary['pending_candidates'], 1)

    def test_jsonl_and_mongo_id(self):
        path = self.root / 'raw.jsonl'
        path.write_text('{"_id":{"$oid":"abc"},"content":"3 phòng ngủ"}\n', encoding='utf-8')
        summary = extract_file(path, self.root)
        row = json.loads(Path(summary['output']).read_text())['records'][0]
        self.assertEqual(row['id'], 'abc')
        self.assertEqual(row['structured']['bedroom'], 3)

    def test_unreadable_text_still_becomes_candidate(self):
        source = self.write_input([{'id': 'a', 'text': 'Biệt thự sân vườn tuyệt đẹp'}])
        summary = extract_file(source, self.root)
        row = json.loads(Path(summary['output']).read_text())['records'][0]
        self.assertEqual(row['status'], 'unresolved')
        self.assertEqual(len(row['candidate_ids']), 1)

    def test_manual_json_rule_is_loaded_without_code_change(self):
        path = self.root / 'rules' / 'modules' / 'house_type.json'
        defaults = json.loads((self.root / 'rules' / 'modules' / '_defaults.json').read_text())
        path.write_text(json.dumps({'field': 'house_type', 'version': 1, 'rules': [{
            'id': 'villa', 'field': 'house_type', 'regex': r'(biệt\s*thự)',
            'normalizer': 'text', 'confidence': 0.95, 'enabled': True
        }], 'policy': defaults['policy']}, ensure_ascii=False), encoding='utf-8')
        source = self.write_input([{'id': 'a', 'text': 'Bán biệt thự sân vườn'}])
        summary = extract_file(source, self.root)
        row = json.loads(Path(summary['output']).read_text())['records'][0]
        self.assertEqual(row['structured']['house_type'], 'biệt thự')

    def test_cli_default_extract_never_calls_learning(self):
        summary = {'records': 1, 'extracted': 1, 'pending_candidates': 0,
                   'output': 'out.json', 'candidates': 'candidates.jsonl'}
        with patch.object(cli, 'extract_file', return_value=summary) as extract, \
                patch.object(cli, 'learn_queue') as learn, redirect_stdout(StringIO()):
            cli.main(['--input', 'raw.json'])
        extract.assert_called_once()
        learn.assert_not_called()

    def test_cli_learn_reads_raw_input(self):
        summary = {'records': 1, 'reviewed_records': 1, 'learned_rules': 0,
                   'rejected_proposals': 0, 'llm_error': None,
                   'no_missing_records': 0, 'module_only_records': 0, 'labelled_records': 1,
                   'bootstrap_records': 0, 'disabled_rules': 0,
                   'log': 'learning.jsonl', 'rule_modules': 'rules/modules',
                   'output': 'output.jsonl', 'output_records': 1,
                   'recovered_output_records': 0}
        with patch.object(cli, 'extract_file') as extract, \
                patch.object(cli, 'learn_raw_file', return_value=summary) as learn, \
                redirect_stdout(StringIO()):
            cli.main(['learn', '--input', 'raw.json', '--max-records', '1'])
        learn.assert_called_once()
        self.assertEqual(learn.call_args.args[0], 'raw.json')
        extract.assert_not_called()

    def test_raw_learning_calls_once_per_record_and_uses_new_module_next(self):
        class Proposer:
            model = 'fake'
            def __init__(self):
                self.seen = []
            def propose(self, record, modules, fields, structured, evidence):
                frontage = next(module for module in modules if module.get('field') == 'frontage_width')
                self.seen.append((record['id'], len(frontage['rules']), dict(structured)))
                if record['id'] == 'a':
                    return {'rules': [{'field': 'frontage_width', 'keyword': 'mặt trước',
                                       'value': '4', 'normalizer': 'float'}]}
                return {'rules': []}
        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'},
                                   {'id': 'b', 'text': 'mặt trước 5m'}])
        proposer = Proposer()
        summary = learn_raw_file(source, self.root, proposer=proposer)
        self.assertEqual(summary['reviewed_records'], 2)
        self.assertEqual(summary['learned_rules'], 1)
        self.assertEqual([item[0] for item in proposer.seen], ['a', 'b'])
        self.assertEqual(proposer.seen[1][1], proposer.seen[0][1] + 1)
        self.assertEqual(proposer.seen[0][2], {})
        self.assertEqual(proposer.seen[1][2], {'frontage_width': 5.0})
        output = [json.loads(line) for line in Path(summary['output']).read_text().splitlines()]
        self.assertEqual([row['structured']['frontage_width'] for row in output], [4.0, 5.0])
        self.assertEqual(summary['output_records'], 2)
        module = json.loads((self.root / 'rules/modules/frontage_width.json').read_text())
        self.assertNotIn('confidence', module['rules'][-1])
        self.assertFalse((self.root / 'data/candidates/candidates.jsonl').exists())
        second = learn_raw_file(source, self.root, proposer=proposer)
        self.assertEqual(second['reviewed_records'], 0)
        self.assertEqual(len(proposer.seen), 2)
        self.assertEqual(len(Path(summary['output']).read_text().splitlines()), 2)

    def test_raw_learning_recovers_output_from_log_without_llm(self):
        class Proposer:
            model = 'fake'
            def propose(self, record, modules, fields, structured, evidence):
                return {'rules': []}
        source = self.write_input([{'id': 'a', 'text': 'Diện tích 60m2'},
                                   {'id': 'b', 'text': 'Diện tích 70m2'}])
        first = learn_raw_file(source, self.root, proposer=Proposer())
        Path(first['output']).unlink()
        with patch.object(Proposer, 'propose', side_effect=AssertionError('LLM called')):
            recovered = learn_raw_file(source, self.root, proposer=Proposer(),
                                       sync_output_only=True)
        rows = [json.loads(line) for line in Path(recovered['output']).read_text().splitlines()]
        self.assertEqual(recovered['recovered_output_records'], 2)
        self.assertEqual(recovered['reviewed_records'], 0)
        self.assertEqual([row['structured']['area'] for row in rows], [60.0, 70.0])

    def test_raw_learning_rejects_rule_not_grounded_in_raw_text(self):
        class Inventing:
            model = 'fake'
            def propose(self, record, modules, fields, structured, evidence):
                return {'rules': [{'field': 'area', 'keyword': 'Diện tích',
                                   'value': '100', 'normalizer': 'float'}]}
        source = self.write_input([{'id': 'a', 'text': 'Bán nhà gần công viên'}])
        summary = learn_raw_file(source, self.root, proposer=Inventing())
        self.assertEqual(summary['learned_rules'], 0)
        self.assertEqual(summary['rejected_proposals'], 1)

    def test_raw_learning_uses_new_log_after_input_changes(self):
        class EmptyProposer:
            model = 'fake'
            def propose(self, record, modules, fields, structured, evidence):
                return {'rules': []}
        source = self.write_input([{'id': 'a', 'text': 'Bán nhà gần công viên'}])
        first = learn_raw_file(source, self.root, proposer=EmptyProposer(), provider='copilot')
        source = self.write_input([{'id': 'a', 'text': 'Bán nhà gần trường học'}])
        second = learn_raw_file(source, self.root, proposer=EmptyProposer(), provider='copilot')
        self.assertEqual(second['reviewed_records'], 1)
        self.assertNotEqual(first['log'], second['log'])
        self.assertTrue(Path(first['log']).exists())
        self.assertTrue(Path(second['log']).exists())

    def test_raw_learning_llm_limit_extracts_the_rest_with_modules_only(self):
        class Proposer:
            model = 'fake'
            def __init__(self):
                self.seen = []
            def propose(self, record, modules, fields, structured, evidence):
                self.seen.append(record['id'])
                return {'labels': {'frontage_width': '4'},
                        'rules': [{'field': 'frontage_width', 'keyword': 'mặt trước',
                                   'value': '4', 'normalizer': 'float'}]}
        source = self.write_input([{'id': 'a', 'text': 'mặt trước 4m'},
                                   {'id': 'b', 'text': 'mặt trước 5m'},
                                   {'id': 'c', 'text': 'mặt trước 6m'}])
        proposer = Proposer()
        summary = learn_raw_file(source, self.root, proposer=proposer, llm_limit=1)
        self.assertEqual(proposer.seen, ['a'])
        self.assertEqual(summary['module_only_records'], 2)
        rows = [json.loads(line) for line in Path(summary['output']).read_text().splitlines()]
        self.assertEqual([row['structured']['frontage_width'] for row in rows], [4.0, 5.0, 6.0])
        # The tag covers exactly the regex match; the learned rule stops at the number.
        self.assertEqual(rows[1]['annotated_text'], '[[frontage_width = 5] mặt trước 5]m')
        log = [json.loads(line) for line in Path(summary['log']).read_text().splitlines()]
        self.assertEqual([row['mode'] for row in log], ['llm', 'module', 'module'])
        self.assertEqual(log[0]['labels']['frontage_width'], 4.0)
        again = learn_raw_file(source, self.root, proposer=proposer)
        self.assertEqual(again['reviewed_records'], 0)
        self.assertEqual(proposer.seen, ['a'])

    def test_annotate_tags_values_inside_raw_text(self):
        text = 'Nhà mặt tiền đường 12m, ngang 5m'
        evidence = [{'field': 'road_width', 'value': 12.0, 'start': 4, 'end': 22},
                    {'field': 'frontage_width', 'value': 5.0, 'start': 24, 'end': 32},
                    {'field': 'province', 'value': 'X', 'start': 24, 'end': 32},
                    {'field': 'bad', 'value': 1, 'start': 20, 'end': 26}]
        self.assertEqual(annotate(text, evidence),
                         'Nhà [[road_width = 12] mặt tiền đường 12m], '
                         '[[frontage_width = 5; province = X] ngang 5m]')
        self.assertEqual(annotate('a b c', [{'field': 'x', 'value': 1, 'start': 0, 'end': 5},
                                            {'field': 'y', 'value': 2, 'start': 2, 'end': 3}]),
                         '[[x = 1] a [[y = 2] b] c]')

    def test_bootstrap_disables_wrong_rule_and_outputs_llm_values(self):
        path = self.root / 'rules/modules/frontage_width.json'
        module = json.loads(path.read_text())
        module['rules'].append({'id': 'frontage_bad', 'field': 'frontage_width',
                                'regex': r'chợ\s*(\d+)m', 'normalizer': 'float', 'enabled': True})
        path.write_text(json.dumps(module, ensure_ascii=False))
        class Proposer:
            model = 'fake'
            def __init__(self):
                self.seen = []
            def propose(self, record, modules, fields, structured, evidence):
                self.seen.append((record['id'], dict(structured)))
                if record['id'] == 'a':
                    return {'labels': {'frontage_width': None, 'bedroom': '3'}, 'rules': []}
                return {'labels': {}, 'rules': []}
        source = self.write_input([{'id': 'a', 'text': 'Nhà cách chợ 12m, x3 giường'},
                                   {'id': 'b', 'text': 'Nhà cách chợ 15m'}])
        proposer = Proposer()
        summary = learn_raw_file(source, self.root, proposer=proposer, bootstrap=1)
        self.assertEqual(summary['bootstrap_records'], 1)
        self.assertEqual(summary['disabled_rules'], 1)
        bad = next(rule for rule in json.loads(path.read_text())['rules'] if rule['id'] == 'frontage_bad')
        self.assertFalse(bad['enabled'])
        self.assertIn('LLM label None', bad['disabled_reason'])
        # Bootstrap: the LLM saw no module output. Afterwards: module output, minus the disabled rule.
        self.assertEqual(proposer.seen[0], ('a', {}))
        self.assertNotIn('frontage_width', proposer.seen[1][1])
        rows = [json.loads(line) for line in Path(summary['output']).read_text().splitlines()]
        self.assertEqual(rows[0]['structured'].get('bedroom'), 3)
        self.assertNotIn('frontage_width', rows[0]['structured'])
        self.assertEqual(rows[0]['llm_fields'], ['bedroom'])
        self.assertIn('[[bedroom = 3] 3]', rows[0]['annotated_text'])
        # Rebuilding output from the log keeps the LLM values of bootstrap records.
        Path(summary['output']).unlink()
        rebuilt = learn_raw_file(source, self.root, proposer=proposer, sync_output_only=True)
        again = [json.loads(line) for line in Path(rebuilt['output']).read_text().splitlines()]
        self.assertEqual(again[0]['structured'].get('bedroom'), 3)

    def test_raw_learning_rejects_rule_that_breaks_a_labelled_record(self):
        answers = {
            # The LLM says record a states no frontage width.
            'a': {'labels': {'frontage_width': None}, 'rules': []},
            # A rule learned from b would read "cách 4m" in a as a frontage width.
            'b': {'labels': {'frontage_width': '6'},
                  'rules': [{'field': 'frontage_width', 'keyword': 'cách',
                             'value': '6', 'normalizer': 'float'}]},
        }
        class Proposer:
            model = 'fake'
            def propose(self, record, modules, fields, structured, evidence):
                return answers[record['id']]
        source = self.write_input([{'id': 'a', 'text': 'Nhà cách 4m tới chợ'},
                                   {'id': 'b', 'text': 'Nhà cách 6m'}])
        # Two runs: the label of a must survive a resume through the log.
        learn_raw_file(source, self.root, proposer=Proposer(), max_records=1)
        summary = learn_raw_file(source, self.root, proposer=Proposer())
        self.assertEqual(summary['learned_rules'], 0)
        self.assertEqual(summary['labelled_records'], 2)
        log = [json.loads(line) for line in Path(summary['log']).read_text().splitlines()]
        self.assertIn('regression on 1 labelled record(s) (a)', log[1]['rejected'][0])

    def test_five_raw_records_inherit_rules_in_order(self):
        source = self.write_input([
            {'id': 'demo-001', 'text': 'Bán nhà diện tích 60m2, mặt trước 4m.'},
            {'id': 'demo-002', 'text': 'Bán nhà diện tích 65m2, mặt trước 5m, phòng ngủ riêng 2.'},
            {'id': 'demo-003', 'text': 'Bán nhà diện tích 70m2, mặt trước 6m, phòng ngủ riêng 3, vệ sinh riêng 2.'},
            {'id': 'demo-004', 'text': 'Bán nhà diện tích 75m2, mặt trước 7m, phòng ngủ riêng 4, vệ sinh riêng 3, lối đi rộng 3m.'},
            {'id': 'demo-005', 'text': 'Bán nhà diện tích 80m2, mặt trước 8m, phòng ngủ riêng 5, vệ sinh riêng 4, lối đi rộng 4m.'},
        ])
        steps = {
            'demo-001': ('frontage_width', 'mặt trước', '4', 'float'),
            'demo-002': ('bedroom', 'phòng ngủ riêng', '2', 'integer'),
            'demo-003': ('bathroom', 'vệ sinh riêng', '2', 'integer'),
        }
        class Proposer:
            model = 'fake'
            def __init__(self):
                self.seen = []
            def propose(self, record, modules, fields, structured, evidence):
                self.seen.append((record['id'], set(structured)))
                value = steps.get(record['id'])
                if value is None:
                    return {'rules': []}
                return {'rules': [dict(zip(('field', 'keyword', 'value', 'normalizer'), value))]}
        proposer = Proposer()
        summary = learn_raw_file(source, self.root, proposer=proposer)
        self.assertEqual(summary['reviewed_records'], 5)
        self.assertEqual(summary['learned_rules'], 3)
        self.assertEqual(summary['rejected_proposals'], 0)
        for index, (_, fields) in enumerate(proposer.seen):
            self.assertEqual(fields, {'area'} | {item[0] for item in list(steps.values())[:index]}
                             | ({'road_width'} if index >= 3 else set()))

    def test_openai_raw_rule_proposer_uses_responses_structured_output(self):
        answer = {'rules': [{'field': 'frontage_width', 'keyword': 'mặt trước',
                             'value': '4', 'normalizer': 'float'}]}
        payload = {'status': 'completed', 'output': [{'type': 'message', 'content': [
            {'type': 'output_text', 'text': json.dumps(answer)}]}],
            'usage': {'input_tokens': 80, 'output_tokens': 20}}
        proposer = RawRuleProposer()
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'test-key'}), \
                patch('agents.raw_rule_proposer.request.urlopen',
                      return_value=BytesIO(json.dumps(payload).encode())) as send:
            result = proposer.propose({'text': 'mặt trước 4m'}, [], {}, {}, [])
        self.assertEqual(result, answer)
        self.assertEqual(proposer.last_usage['input_tokens'], 80)
        outgoing = json.loads(send.call_args.args[0].data)
        self.assertEqual(outgoing['model'], 'gpt-6-sol')
        self.assertEqual(outgoing['text']['format']['type'], 'json_schema')
        self.assertEqual(send.call_args.args[0].get_header('Authorization'), 'Bearer test-key')

    def test_openai_raw_rule_proposer_requires_api_key(self):
        proposer = RawRuleProposer()
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}):
            with self.assertRaisesRegex(RuntimeError, 'OPENAI_API_KEY'):
                proposer.propose({'text': 'mặt trước 4m'}, [], {}, {}, [])

    def test_openai_429_quota_error_is_visible_and_not_retried(self):
        detail = {'error': {'code': 'credit_balance_exhausted',
                            'type': 'insufficient_quota', 'message': 'Credits exhausted'}}
        error = HTTPError('https://api.openai.com/v1/responses', 429, 'Too Many Requests',
                          {'x-request-id': 'req-test'}, BytesIO(json.dumps(detail).encode()))
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'test-key'}), \
                patch('agents.raw_rule_proposer.request.urlopen', side_effect=error) as send:
            with self.assertRaisesRegex(RuntimeError, 'credit_balance_exhausted'):
                RawRuleProposer().propose({'text': 'mặt trước 4m'}, [], {}, {}, [])
        self.assertEqual(send.call_count, 1)

    def test_openai_429_temporary_rate_limit_retries(self):
        detail = {'error': {'code': 'slow_down', 'type': 'rate_limit_error',
                            'message': 'Please slow down'}}
        error = HTTPError('https://api.openai.com/v1/responses', 429, 'Too Many Requests',
                          {'Retry-After': '1'}, BytesIO(json.dumps(detail).encode()))
        success = {'status': 'completed', 'output': [{'type': 'message',
                    'content': [{'type': 'output_text', 'text': '{"rules": []}'}]}]}
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'test-key'}), \
                patch('agents.raw_rule_proposer.request.urlopen',
                      side_effect=[error, BytesIO(json.dumps(success).encode())]) as send, \
                patch('agents.raw_rule_proposer.time.sleep') as sleep:
            self.assertEqual(RawRuleProposer().propose({'text': 'nhà đẹp'}, [], {}, {}, []),
                             {'rules': []})
        self.assertEqual(send.call_count, 2)
        self.assertGreaterEqual(sleep.call_args.args[0], 1)

    def test_copilot_cli_proposer_reads_json_without_tool_permissions(self):
        completed = subprocess.CompletedProcess([], 0, '{"rules": []}', '')
        with patch('agents.copilot_rule_proposer.subprocess.run', return_value=completed) as run:
            result = CopilotRuleProposer().propose({'text': 'Bán nhà đẹp'}, [], {}, {}, [])
        self.assertEqual(result, {'rules': []})
        command = run.call_args.args[0]
        self.assertEqual(command[0], 'copilot')
        self.assertIn('-s', command)
        self.assertNotIn('--allow-all', command)
        self.assertIn('--no-custom-instructions', command)
        self.assertIn('raw_text', run.call_args.kwargs['input'])

    def test_raw_learning_selects_copilot_provider(self):
        source = self.write_input([{'id': 'a', 'text': 'Bán nhà đẹp'}])
        with patch('pipeline.learn_raw.CopilotRuleProposer') as factory:
            factory.return_value.model = 'copilot:default'
            factory.return_value.last_usage = {}
            factory.return_value.propose.return_value = {'rules': []}
            result = learn_raw_file(source, self.root, provider='copilot')
        factory.assert_called_once()
        self.assertEqual(result['reviewed_records'], 1)
        self.assertIn('.copilot.raw_rules.jsonl', result['log'])

    def test_cli_review_and_promote_are_separate(self):
        reviewed = {'reviewed_candidates': 1, 'pending_candidates': 1,
                    'llm_errors': [], 'candidates': 'candidates.jsonl'}
        promoted = {'learned_rules': 0, 'pending_proposals': 1,
                    'rule_modules': 'rules/modules'}
        with patch.object(cli, 'learn_queue', return_value=reviewed) as review, \
                patch.object(cli, 'promote_queue', return_value=promoted) as promote, \
                redirect_stdout(StringIO()):
            cli.main(['review', '--max-reviews', '1'])
            self.assertFalse(review.call_args.kwargs['promote'])
            promote.assert_not_called()
            cli.main(['promote', '--min-confidence', '0.95'])
            promote.assert_called_once()
            self.assertEqual(review.call_count, 1)

    def test_migrate_candidates_adds_conf_without_changing_status(self):
        path = self.root / 'legacy.jsonl'
        original = [
            {'candidate_id': 'a', 'source_id': 's1', 'text': 'x', 'status': 'pending'},
            {'candidate_id': 'b', 'source_id': 's2', 'text': 'mặt trước 4m', 'status': 'pending',
             'proposal': {'decision': 'ACCEPT', 'field': 'frontage_width',
                          'keyword': 'mặt trước', 'value': '4', 'normalizer': 'float',
                          'confidence': 0.95}},
            {'candidate_id': 'c', 'source_id': 's3', 'text': 'z', 'status': 'rejected',
             'reason': 'ambiguous'},
            {'candidate_id': 'd', 'source_id': 's4', 'text': 'w', 'status': 'needs_review',
             'llm_decision': {'decision': 'ACCEPT', 'confidence': 0.99}},
        ]
        path.write_text(''.join(json.dumps(item) + '\n' for item in original))
        with redirect_stdout(StringIO()):
            cli.main(['migrate-candidates', '--candidates', str(path)])
        migrated = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual([item['status'] for item in migrated], [item['status'] for item in original])
        self.assertEqual([item['conf'] for item in migrated], [0.0, 0.48, 0.0, 0.0])
        self.assertNotIn('confidence', migrated[1]['proposal'])


if __name__ == '__main__':
    unittest.main()
