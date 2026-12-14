"""Validate structured values and their provenance before publishing output."""
from __future__ import annotations

import math
from typing import Any


class ValidationAgent:
    def __init__(self, fields: dict[str, Any]) -> None:
        self.fields = fields

    def validate(self, text: str, structured: dict, evidence: list[dict]) -> list[dict]:
        errors = []
        for field, value in structured.items():
            spec = self.fields.get(field)
            kind = spec['type'] if spec else None
            valid = ((kind == 'string' and isinstance(value, str) and bool(value.strip())) or
                     (kind in {'integer', 'money'} and isinstance(value, int) and not isinstance(value, bool) and value >= 0) or
                     (kind == 'number' and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0))
            if not valid:
                errors.append({'type': 'INVALID_VALUE', 'field': field, 'value': value})
        for item in evidence:
            if text[item['start']:item['end']] != item['text'] or structured.get(item['field']) != item['value']:
                errors.append({'type': 'INVALID_PROVENANCE', 'field': item['field'], 'rule_id': item['rule_id']})
        return errors
