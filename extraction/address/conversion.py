"""Add the two-level address (since 01/07/2025) next to the three-level one.

method (field `new_address_method`)
- site: the page states the new address
- converted: the old ward became part of exactly one new ward
- converted_history: as above, through a merger before 2025
- text: the old ward was divided and the listing names one of the new wards
- ambiguous: the old ward was divided; `new_ward_candidates` lists the possible new wards
- province_only: the old ward is unknown
A divided ward is never assigned by guessing.
"""
from __future__ import annotations

import re
from typing import Any

from real_estate_personalization.extraction.address.gazetteer import Gazetteer, accent_key, bare_key
from real_estate_personalization.extraction.address.resolver import NEARBY, OLD_MARK, TAIL, Resolution

FIELDS = ('new_province', 'new_province_code', 'new_ward', 'new_ward_code', 'new_address_method',
          'new_ward_candidates', 'full_address_old', 'full_address_new')
WORD = re.compile(r'(?:[^\W_][\u0300-\u036f]*)+')
LABELS = {('phường',), ('xã',), ('p',), ('đặc', 'khu')}
RENAMED = {'nay', 'mới', 'thành'}


def convert(text: str, address: Resolution, gazetteer: Gazetteer
            ) -> tuple[dict[str, str], list[dict[str, Any]], list[dict[str, Any]]]:
    province = gazetteer.successor.get(bare_key(address.province.name))
    if province is None:
        return {}, [], []
    values = {'new_province': gazetteer.current[province][0], 'new_province_code': gazetteer.current_codes[province]}
    code = address.ward[1] if address.ward else None
    old = code if code in gazetteer.conversion else gazetteer.history.get(code or '')
    targets = gazetteer.conversion.get(old or '', [])
    if address.current:
        values['new_province'], values['new_ward'] = address.current
        key = bare_key(values['new_province'])
        values['new_province_code'] = gazetteer.current_codes[key]
        found = [ward for ward, (name, _, place) in gazetteer.new_wards.items()
                 if place == key and name == values['new_ward']]
        if len(found) == 1:
            values['new_ward_code'] = found[0]
        warnings = []
        if targets and found and not set(found) & set(targets):
            warnings.append({'type': 'NEW_ADDRESS_CONFLICT', 'field': 'new_ward', 'text': values['new_ward'],
                             'other': [gazetteer.new_wards[item][0] for item in targets]})
        return {**values, 'new_address_method': 'site'}, [], warnings
    if len(targets) == 1:
        return {**values, **_ward(gazetteer, targets[0]),
                'new_address_method': 'converted' if old == code else 'converted_history'}, [], []
    if not targets:
        return {**values, 'new_address_method': 'province_only'}, [], []
    stated = _stated(text, address, gazetteer, targets)
    if stated:
        target, (start, end) = stated
        item = {'field': 'new_ward', 'value': gazetteer.new_wards[target][0], 'rule_id': 'new_address_text',
                'text': text[start:end], 'start': start, 'end': end, 'confidence': 0.8}
        return {**values, **_ward(gazetteer, target), 'new_address_method': 'text'}, [item], []
    names = sorted(gazetteer.new_wards[item][0] for item in targets)
    return {**values, 'new_ward_candidates': ' | '.join(names), 'new_address_method': 'ambiguous'}, [], []


def _ward(gazetteer: Gazetteer, code: str) -> dict[str, str]:
    name, _, province = gazetteer.new_wards[code]
    return {'new_ward': name, 'new_ward_code': code, 'new_province': gazetteer.current[province][0],
            'new_province_code': gazetteer.current_codes[province]}


def _stated(text: str, address: Resolution, gazetteer: Gazetteer, targets: list[str]) -> tuple[str, tuple[int, int]] | None:
    """Exactly one candidate is named with a ward label, and the name cannot mean an old ward nearby."""
    tail = text.rfind(TAIL)
    mark = OLD_MARK.search(text)
    words = [(match[0], accent_key(match[0]), match.start(), match.end()) for match in WORD.finditer(
        text, mark.end() if mark else 0, tail if tail >= 0 else len(text))]
    keys = [word[1] for word in words]
    found: dict[str, tuple[int, int]] = {}
    for target in targets:
        name = accent_key(gazetteer.new_wards[target][0]).split()
        # "phường Thanh Xuân Trung" is an old ward, not the new ward Thanh Xuân.
        longer = [key.split()[len(name):] for key in (address.district.wards if address.district else ())
                  if key.split()[:len(name)] == name and len(key.split()) > len(name)]
        also_old = bool(address.district and bare_key(' '.join(name)) in address.district.wards)
        for label in LABELS:
            pattern = list(label) + name
            for index in range(len(keys) - len(pattern) + 1):
                if keys[index:index + len(pattern)] != pattern:
                    continue
                rest = keys[index + len(pattern):]
                if any(rest[:len(tail_words)] == tail_words for tail_words in longer):
                    continue
                before = keys[max(0, index - 3):index]
                after = keys[index + len(pattern):index + len(pattern) + 1]
                # "xã Suối Kiết mới", "nay là phường An Khánh" name the new unit even when an old one shares the name.
                renamed = bool(RENAMED & set(before[-2:])) or after == ['mới']
                if any(word in NEARBY for word in before) or (also_old and not renamed) or after == ['cũ']:
                    continue
                found.setdefault(target, (words[index][2], words[index + len(pattern) - 1][3]))
    return next(iter(found.items())) if len(found) == 1 else None


def full_addresses(values: dict[str, Any], address: Resolution, text: str, gazetteer: Gazetteer) -> dict[str, str]:
    """Readable addresses in both systems; the new one only when its ward is known."""
    house, street, alley = (values.get(name) for name in ('house_number', 'street', 'alley'))
    if street and re.match(r'Số \d|\d', street):
        street = f'Đường {street}'
    if house and street and not alley:
        front = [f'{house} {street}']
    else:
        front = [item for item in (house, alley, street) if item]
    result = {}
    place = []
    if address.ward:
        names = address.district.wards.get(bare_key(address.ward[0]), []) if address.district else []
        full = next((ward.full_name for ward in names if ward.code == address.ward[1]), address.ward[0])
        place.append(full)
    if address.district:
        span = address.spans.get('district')
        place.append(address.district.full_name(text[slice(*span)] if span else ''))
    result['full_address_old'] = ', '.join(front + place + [address.province.full_name])
    if 'new_ward' in values:
        code = values.get('new_ward_code')
        ward = gazetteer.new_wards[code][1] if code else values['new_ward']
        result['full_address_new'] = ', '.join(front + [ward, gazetteer.current_names[bare_key(values['new_province'])]])
    return result
