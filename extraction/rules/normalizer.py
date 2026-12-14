"""Generic value conversion driven by each rule module's configuration."""
from __future__ import annotations

import re
from typing import Any


def number(raw: str) -> float:
    token = raw.replace(' ', '')
    if token.count(',') + token.count('.') == 1 and len(re.split(r'[,.]', token)[1]) <= 2:
        return float(token.replace(',', '.'))
    return float(token.replace(',', '').replace('.', ''))


def normalize(raw: str, rule: dict[str, Any]) -> str | int | float:
    raw = raw.strip()
    kind = rule['normalizer']
    if kind == 'text':
        return raw
    if kind == 'unit_sum':
        config = rule['normalizer_config']
        ignore_case = rule['policy']['ignore_case']
        pattern = re.compile(config['component_regex'], re.IGNORECASE if ignore_case else 0)
        multipliers = {(unit.casefold() if ignore_case else unit): factor
                       for unit, factor in config['unit_multipliers'].items()}
        total = 0.0
        position = 0
        matched = False
        for part in pattern.finditer(raw):
            if raw[position:part.start()].strip():
                raise ValueError('Unrecognized text in unit value')
            unit = part.group('unit')
            factor = multipliers.get(unit.casefold() if ignore_case else unit)
            if factor is None:
                raise ValueError('Unit is not configured in rule module')
            total += number(part.group('amount')) * factor
            position = part.end()
            matched = True
        if not matched or raw[position:].strip():
            raise ValueError('Invalid unit value')
        return int(total)
    value = number(raw)
    if kind == 'integer':
        if not value.is_integer():
            raise ValueError('Expected integer')
        return int(value)
    if kind == 'float':
        return value
    raise ValueError(f'Unknown normalizer: {kind}')
