"""Versioned JSON rule modules. Each field is an independent module."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class RuleMemory:
    def __init__(self, directory: str | Path, fields: dict[str, Any]) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.fields = fields

    def list(self) -> list[dict[str, Any]]:
        rules: list[dict[str, Any]] = []
        for path in sorted(self.directory.glob('*.json')):
            if path.name.startswith('_'):
                continue
            module = json.loads(path.read_text(encoding='utf-8'))
            field = module.get('field')
            if field not in self.fields or path.stem != field:
                raise ValueError(f'Invalid rule module: {path}')
            if 'policy' not in module:
                raise ValueError(f'Rule module needs policy: {path}')
            self._validate_policy(module['policy'])
            for rule in module.get('rules', []):
                self.validate(rule, field, module)
                if rule.get('enabled', True):
                    effective = dict(rule)
                    effective['policy'] = self.policy_for(field, module, rule)
                    config = module.get('normalizers', {}).get(rule['normalizer'])
                    if config is not None:
                        effective['normalizer_config'] = config
                    rules.append(effective)
        return rules

    def policy_for(self, field: str, module: dict[str, Any] | None = None,
                   rule: dict[str, Any] | None = None) -> dict[str, Any]:
        if module is None:
            path = self.directory / f'{field}.json'
            module = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if rule and 'policy' in rule:
            return rule['policy']
        if 'policy' in module:
            return module['policy']
        defaults = self.directory / '_defaults.json'
        return json.loads(defaults.read_text(encoding='utf-8'))['policy']

    def normalizer_config(self, field: str, kind: str) -> dict[str, Any] | None:
        path = self.directory / f'{field}.json'
        if not path.exists():
            return None
        module = json.loads(path.read_text(encoding='utf-8'))
        return module.get('normalizers', {}).get(kind)

    def learning_template(self, field: str, kind: str) -> dict[str, Any]:
        defaults = json.loads((self.directory / '_defaults.json').read_text(encoding='utf-8'))['learning']
        path = self.directory / f'{field}.json'
        module = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        override = module.get('learning', {})
        template = {**defaults, **override,
                    'value_patterns': {**defaults['value_patterns'], **override.get('value_patterns', {})}}
        if kind == 'unit_sum':
            config = self.normalizer_config(field, kind)
            if config:
                template['value_patterns'][kind] = config['value_regex']
        for key in ('separator_regex', 'keyword_space_regex'):
            if not isinstance(template.get(key), str) or re.compile(template[key]).groups:
                raise ValueError(f'Invalid learning template {key}')
        for pattern in template['value_patterns'].values():
            if not isinstance(pattern, str) or not pattern or re.compile(pattern).groups:
                raise ValueError('Learning value regex must have no capture groups')
        return template

    def validate(self, rule: dict[str, Any], field: str | None = None,
                 module: dict[str, Any] | None = None) -> None:
        if not isinstance(rule, dict) or rule.get('field') not in self.fields:
            raise ValueError('Rule field is not in schema')
        if field and rule['field'] != field:
            raise ValueError('Rule field does not match module')
        if not isinstance(rule.get('id'), str) or not rule['id']:
            raise ValueError('Rule needs id')
        expression = rule.get('regex')
        if not isinstance(expression, str) or not expression or len(expression) > 300:
            raise ValueError('Rule needs a bounded regex')
        policy = self.policy_for(rule['field'], module, rule)
        self._validate_policy(policy)
        compiled = re.compile(expression, re.IGNORECASE if policy['ignore_case'] else 0)
        if compiled.groups != 1:
            raise ValueError('Rule regex must have exactly one capture group')
        if rule.get('normalizer') not in {'integer', 'float', 'unit_sum', 'text'}:
            raise ValueError('Unsupported normalizer')
        expected = self.fields[rule['field']]['type']
        allowed = {'string': {'text'}, 'integer': {'integer'}, 'number': {'float'},
                   'money': {'unit_sum'}}
        if rule['normalizer'] not in allowed.get(expected, set()):
            raise ValueError('Rule normalizer conflicts with field type')
        if rule['normalizer'] == 'unit_sum':
            config = ((module or {}).get('normalizers', {}).get('unit_sum')
                      or self.normalizer_config(rule['field'], 'unit_sum'))
            if not isinstance(config, dict):
                raise ValueError('unit_sum needs configuration in its JSON module')
            flags = re.IGNORECASE if policy['ignore_case'] else 0
            component = re.compile(config.get('component_regex', ''), flags)
            value = re.compile(config.get('value_regex', ''), flags)
            multipliers = config.get('unit_multipliers')
            if (not component.pattern or {'amount', 'unit'} - component.groupindex.keys()
                    or not value.pattern or value.groups
                    or not isinstance(multipliers, dict) or not multipliers
                    or any(not isinstance(unit, str) or not unit or
                           not isinstance(factor, (int, float)) or factor <= 0
                           for unit, factor in multipliers.items())):
                raise ValueError('Invalid unit_sum configuration')
        if 'confidence' in rule:
            confidence = rule['confidence']
            if (not isinstance(confidence, (int, float)) or isinstance(confidence, bool)
                    or not 0 <= confidence <= 1):
                raise ValueError('Invalid rule confidence')

    @staticmethod
    def _validate_policy(policy: dict[str, Any]) -> None:
        if not isinstance(policy, dict):
            raise ValueError('Rule policy must be an object')
        context = policy.get('context')
        if (not isinstance(policy.get('priority'), int) or
                not isinstance(policy.get('ignore_case'), bool) or
                policy.get('selection') not in {'first', 'last'} or
                policy.get('on_overlap') not in {'skip', 'allow'} or
                not isinstance(context, dict) or
                not isinstance(context.get('before_chars'), int) or context['before_chars'] < 0):
            raise ValueError('Invalid rule policy')
        for key in ('delimiters', 'require_any', 'exclude_any'):
            values = context.get(key)
            if not isinstance(values, list) or any(not isinstance(item, str) or not item for item in values):
                raise ValueError(f'Invalid rule context {key}')

    def disable(self, field: str, rule_id: str, reason: str) -> None:
        path = self.directory / f'{field}.json'
        module = json.loads(path.read_text(encoding='utf-8'))
        rule = next((item for item in module['rules'] if item['id'] == rule_id), None)
        if rule is None:
            raise ValueError(f'Rule {rule_id} not found in {path}')
        rule['enabled'] = False
        rule['disabled_reason'] = reason
        rule['disabled_at'] = datetime.now(timezone.utc).isoformat()
        module['version'] += 1
        temporary = path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(module, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temporary.replace(path)

    def add(self, rule: dict[str, Any], evidence_ids: list[str], source_ids: list[str]) -> dict[str, Any]:
        field = rule['field']
        path = self.directory / f'{field}.json'
        module = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {
            'field': field, 'version': 0, 'policy': self.policy_for(field), 'rules': []}
        self.validate(rule, field, module)
        if any(existing['id'] == rule['id'] or existing['regex'].casefold() == rule['regex'].casefold()
               for existing in module['rules']):
            raise ValueError('Rule already exists')
        saved = {**rule, 'version': 1, 'evidence_ids': evidence_ids, 'source_ids': source_ids,
                 'created_at': datetime.now(timezone.utc).isoformat()}
        module['rules'].append(saved)
        module['version'] += 1
        temporary = path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(module, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temporary.replace(path)
        return saved
