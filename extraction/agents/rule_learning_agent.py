"""Promote LLM proposals only after independent evidence and local validation."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from typing import Any

from real_estate_personalization.extraction.memory.rule_memory import RuleMemory
from real_estate_personalization.extraction.rules.normalizer import normalize
from real_estate_personalization.extraction.rules.rule_engine import RuleEngine


class RuleLearningAgent:
    NORMALIZERS = {'integer', 'float', 'unit_sum', 'text'}

    def __init__(self, rule_memory: RuleMemory, fields: dict[str, Any],
                 min_sources: int = 2, min_confidence: float = 0.90,
                 confidence_policy: dict[str, Any] | None = None) -> None:
        self.rule_memory = rule_memory
        # Address fields are checked against the gazetteer and never learned as literal rules.
        self.fields = {name: spec for name, spec in fields.items() if spec.get('learnable', True)}
        self.min_sources = min_sources
        self.min_confidence = min_confidence
        self.confidence_policy = confidence_policy

    def validate_decision(self, candidate: dict, decision: dict) -> dict | None:
        if decision.get('decision') != 'ACCEPT':
            return None
        field = decision.get('field')
        keyword = str(decision.get('keyword') or '').strip()
        value = str(decision.get('value') or '').strip()
        normalizer = decision.get('normalizer')
        clause = candidate.get('residual_text', candidate['text'])
        if (field not in self.fields or normalizer not in self.NORMALIZERS or
                not keyword or not value or
                keyword.casefold() not in clause.casefold() or value.casefold() not in clause.casefold()):
            return None
        field_type = self.fields[field]['type']
        allowed = {'string': {'text'}, 'integer': {'integer'}, 'number': {'float'}, 'money': {'unit_sum'}}
        if normalizer not in allowed.get(field_type, set()):
            return None
        if len(keyword) > 40 or len(value) > 80 or keyword.casefold() == value.casefold():
            return None
        config = self.rule_memory.normalizer_config(field, normalizer)
        if normalizer == 'unit_sum' and config is None:
            return None
        rule = {'field': field, 'normalizer': normalizer, 'normalizer_config': config,
                'policy': self.rule_memory.policy_for(field)}
        try:
            expected_value = normalize(value, rule)
        except (TypeError, ValueError):
            return None
        template = self.rule_memory.learning_template(field, normalizer)
        regex = self._build_regex(keyword, value, normalizer, clause, template)
        if not regex:
            return None
        rule = {'field': field, 'regex': regex, 'normalizer': normalizer,
                'confidence': 0.0, 'enabled': True}
        self.rule_memory.validate({'id': 'proposal', **rule})
        effective_rule = {'id': 'proposal', **rule, 'policy': self.rule_memory.policy_for(field)}
        if config is not None:
            effective_rule['normalizer_config'] = config
        result, evidence = RuleEngine([effective_rule]).apply(clause)
        if (field not in result or not evidence or
                result[field] != expected_value):
            return None
        return {'field': field, 'regex': regex, 'normalizer': normalizer,
                'keyword': keyword, 'value': value}

    def update_confidence(self, candidates: list[dict[str, Any]]) -> None:
        """Score validated proposal groups from independent source evidence."""
        if self.confidence_policy is None:
            raise ValueError('Confidence policy is required to score candidates')
        policy = self.confidence_policy
        groups: dict[tuple[str, str, str], list[tuple[dict, dict]]] = defaultdict(list)
        for item in candidates:
            decision = item.get('llm_decision')
            if isinstance(decision, dict):
                decision.pop('confidence', None)
            proposal = item.get('proposal')
            if isinstance(proposal, dict):
                proposal.pop('confidence', None)
            item['conf'] = 0.0
            item.pop('score_evidence', None)
            if not isinstance(proposal, dict) or proposal.get('decision') != 'ACCEPT':
                continue
            checked = self.validate_decision(item, proposal)
            if checked is None:
                item.pop('proposal', None)
                if item.get('status') == 'pending':
                    item['status'] = 'needs_review'
                    item['last_error'] = 'Saved proposal failed local validation'
                continue
            key = (checked['field'], checked['regex'], checked['normalizer'])
            groups[key].append((item, checked))
        for key, entries in groups.items():
            sources = {item['source_id'] for item, _ in entries}
            values = {checked['value'].casefold() for _, checked in entries}
            sites = {item.get('site') for item, _ in entries if item.get('site') not in {None, 'unknown'}}
            score = (policy['base_validated']
                     + policy['per_independent_source'] * min(len(sources), policy['max_counted_sources'])
                     + policy['per_extra_value'] * min(max(0, len(values) - 1), policy['max_counted_extra_values'])
                     + (policy['cross_site_bonus'] if len(sites) >= 2 else 0))
            score = round(min(policy['max_conf'], score), 3)
            group_id = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode('utf-8')).hexdigest()[:16]
            for item, _ in entries:
                item['conf'] = score
                item['score_evidence'] = {'group_id': group_id, 'independent_sources': len(sources),
                                          'distinct_values': len(values), 'sites': len(sites),
                                          'policy_version': policy['version']}

    @staticmethod
    def _build_regex(keyword: str, value: str, normalizer: str, clause: str,
                     template: dict[str, Any]) -> str | None:
        keywords = list(re.finditer(re.escape(keyword), clause, re.IGNORECASE))
        values = list(re.finditer(re.escape(value), clause, re.IGNORECASE))
        pairs = []
        for marker_match in keywords:
            for value_match in values:
                if marker_match.end() <= value_match.start():
                    pairs.append((value_match.start() - marker_match.end(), True))
                elif value_match.end() <= marker_match.start():
                    pairs.append((marker_match.start() - value_match.end(), False))
        if not pairs:
            return None
        _, before = min(pairs, key=lambda pair: pair[0])
        if normalizer == 'text':
            capture = '(' + re.escape(value) + ')'
        else:
            value_pattern = template['value_patterns'].get(normalizer)
            if not value_pattern:
                return None
            capture = '(' + value_pattern + ')'
        marker = re.escape(keyword).replace(r'\ ', template['keyword_space_regex'])
        separator = template['separator_regex']
        return marker + separator + capture if before else capture + separator + marker

    def learn(self, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        groups = defaultdict(list)
        for item in candidates:
            proposal = item.get('proposal')
            if item.get('status') != 'pending' or not proposal:
                continue
            checked = self.validate_decision(item, proposal)
            if checked:
                key = (checked['field'], checked['regex'], checked['normalizer'])
                groups[key].append((item, checked))
        learned = []
        existing = self.rule_memory.list()
        for (field, regex, normalizer), entries in groups.items():
            sources = {item['source_id'] for item, _ in entries}
            confidence = min(float(item.get('conf', 0)) for item, _ in entries)
            values = {proposal['value'].casefold() for _, proposal in entries}
            if (len(sources) < self.min_sources or confidence < self.min_confidence or
                    (normalizer != 'text' and len(values) < 2)):
                continue
            if any(rule['field'] == field and rule['regex'].casefold() == regex.casefold() for rule in existing):
                for item, _ in entries:
                    item['status'] = 'covered'
                continue
            # A proposal must not steal a span already owned by another field.
            conflict = False
            for item, _ in entries:
                clause = item.get('residual_text', item['text'])
                _, evidence = RuleEngine(existing).apply(clause)
                match = re.search(regex, clause, re.IGNORECASE)
                if match and any(ev['field'] != field and match.start() < ev['end'] and match.end() > ev['start'] for ev in evidence):
                    conflict = True
                    break
            if conflict:
                continue
            rule_id = field + '_' + hashlib.sha256(regex.encode('utf-8')).hexdigest()[:10]
            rule = {'id': rule_id, 'field': field, 'regex': regex, 'normalizer': normalizer,
                    'confidence': round(confidence, 3), 'enabled': True}
            saved = self.rule_memory.add(rule, sorted(item['candidate_id'] for item, _ in entries), sorted(sources))
            learned.append(saved)
            effective_saved = {**saved, 'policy': self.rule_memory.policy_for(field)}
            config = self.rule_memory.normalizer_config(field, normalizer)
            if config is not None:
                effective_saved['normalizer_config'] = config
            existing.append(effective_saved)
            for item, _ in entries:
                item['status'] = 'promoted'
                item['rule_id'] = rule_id
        return learned
