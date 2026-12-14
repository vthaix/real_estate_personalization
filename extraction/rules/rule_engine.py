"""Execute only patterns and policies supplied by JSON rule modules."""
from __future__ import annotations

import re
from typing import Any

from real_estate_personalization.extraction.rules.normalizer import normalize


class RuleEngine:
    def __init__(self, rules: list[dict[str, Any]]) -> None:
        ordered = sorted(rules, key=lambda rule: -rule['policy']['priority'])
        self.rules = [
            (rule, re.compile(rule['regex'], re.IGNORECASE if rule['policy']['ignore_case'] else 0))
            for rule in ordered
        ]

    def apply(self, text: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        structured: dict[str, Any] = {}
        evidence: list[dict[str, Any]] = []
        occupied: list[tuple[int, int]] = []
        for rule, pattern in self.rules:
            policy = rule['policy']
            for match in pattern.finditer(text):
                if (policy['on_overlap'] == 'skip' and
                        any(match.start() < end and match.end() > start for start, end in occupied)):
                    continue
                context = policy['context']
                prefix = text[max(0, match.start() - context['before_chars']):match.start()]
                for delimiter in context['delimiters']:
                    prefix = prefix.rsplit(delimiter, 1)[-1]
                window = prefix + match.group(0)
                if policy['ignore_case']:
                    window = window.casefold()
                required = context['require_any']
                excluded = context['exclude_any']
                if policy['ignore_case']:
                    required = [term.casefold() for term in required]
                    excluded = [term.casefold() for term in excluded]
                if required and not any(term in window for term in required):
                    continue
                if any(term in window for term in excluded):
                    continue
                try:
                    value = normalize(match.group(1), rule)
                except (TypeError, ValueError):
                    continue
                if value == '':
                    continue
                if rule['field'] in structured and policy['selection'] == 'first':
                    continue
                if rule['field'] in structured:
                    evidence = [item for item in evidence if item['field'] != rule['field']]
                structured[rule['field']] = value
                occupied.append(match.span())
                item = {'field': rule['field'], 'value': value, 'rule_id': rule['id'],
                        'text': match.group(0), 'start': match.start(), 'end': match.end()}
                if 'confidence' in rule:
                    item['confidence'] = rule['confidence']
                evidence.append(item)
        return structured, sorted(evidence, key=lambda item: item['start'])
