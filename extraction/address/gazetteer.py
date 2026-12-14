"""Offline administrative gazetteer: province -> district -> ward lookup."""
from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / 'data/admin'
PREFIX = re.compile(r'^(?:thành phố|thị xã|thị trấn|đặc khu|tỉnh|quận|huyện|phường|xã|tp|tx|tt)\s+(?=\S)')
# Old tone placement is canonical (Hòa, Thủy). "qu" is a consonant, so Quý/Quỳnh stay unchanged.
_NEW, _OLD = 'oàoáoảoãoạoèoéoẻoẽoẹuỳuýuỷuỹuỵ', 'òaóaỏaõaọaòeóeỏeõeọeùyúyủyũyụy'
_TONES = {_NEW[i:i + 2]: _OLD[i:i + 2] for i in range(0, len(_NEW), 2)}
_TONES.update({key.capitalize(): value.capitalize() for key, value in list(_TONES.items())})
_TONES.update({key.upper(): value.upper() for key, value in list(_TONES.items())})
_TONE = re.compile(r'(?<![qQ])(?:' + '|'.join(_TONES) + r')(?!\w)')


def canonical(text: str) -> str:
    """One spelling for equivalent Vietnamese text: NFC, old tone placement, single spaces."""
    text = ' '.join(unicodedata.normalize('NFC', text).split())
    return _TONE.sub(lambda match: _TONES[match[0]], text)


def accent_key(text: str) -> str:
    return ' '.join(re.findall(r'[^\W_]+', canonical(text).casefold()))


def plain_key(text: str) -> str:
    text = unicodedata.normalize('NFD', accent_key(text)).replace('đ', 'd')
    return ''.join(char for char in text if not unicodedata.combining(char))


def bare_key(text: str) -> str:
    """Accented name without its unit type; "Phường 05" and "Phường 5" are equal."""
    key = PREFIX.sub('', accent_key(text))
    return str(int(key)) if key.isdecimal() else key


def unit_type(text: str) -> str | None:
    match = PREFIX.match(accent_key(text))
    if not match:
        return None
    kind = match[0].strip()
    return {'tp': 'thành phố', 'tx': 'thị xã', 'tt': 'thị trấn'}.get(kind, kind)


def bare_name(name: str) -> str:
    name = canonical(name)
    match = PREFIX.match(name.casefold())
    bare = name[match.end():] if match else name
    return str(int(bare)) if bare.isdecimal() else bare


@dataclass
class Ward:
    code: str
    name: str
    full_name: str
    last_seen: str


@dataclass
class District:
    """Every historical unit sharing one name in a province (Huyện/Quận An Dương)."""
    name: str
    province: 'Province'
    code: str | None = None
    units: list[tuple[str, str]] = field(default_factory=list)  # (full name, last seen)
    wards: dict[str, list[Ward]] = field(default_factory=lambda: defaultdict(list))

    def full_name(self, text: str = '') -> str:
        """The unit whose type the text states, otherwise the newest one."""
        kind = unit_type(text) if text else None
        return max(self.units, key=lambda item: (kind is not None and unit_type(item[0]) == kind, item[1]))[0]

    def find_ward(self, text: str) -> tuple[str, str | None] | None:
        """Return (name, code); code is None when two current units share the name."""
        found = self.wards.get(bare_key(text))
        if not found:
            plain = plain_key(PREFIX.sub('', accent_key(text)))
            names = [key for key in self.wards if plain_key(key) == plain]
            if len(names) != 1:
                return None
            found = self.wards[names[0]]
        kind = unit_type(text)
        typed = [ward for ward in found if kind and unit_type(ward.full_name) == kind] or found
        newest = max(ward.last_seen for ward in typed)
        best = [ward for ward in typed if ward.last_seen == newest]
        codes = {ward.code for ward in best}
        return best[0].name, codes.pop() if len(codes) == 1 else None


@dataclass
class Province:
    code: str
    name: str
    keys: set[str]
    districts: dict[str, District] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    full_name: str = ''
    shared: set[str] = field(default_factory=set)  # names of two current districts (TP/huyện Cao Lãnh)

    def find_district(self, text: str, ward: str = '') -> District | None:
        key = bare_key(text)
        key = self.aliases.get(key, key)
        if key in self.shared:
            # Sites also write "Huyện Kỳ Anh" for wards that now belong to Thị xã Kỳ Anh.
            typed = self.districts.get(f'{unit_type(text)} {key}')
            same = [item for name, item in self.districts.items() if PREFIX.sub('', name) == key]
            holders = [item for item in same if ward and item.find_ward(ward)]
            return typed if typed in holders or len(holders) != 1 else holders[0]
        if key in self.districts:
            return self.districts[key]
        plain = plain_key(key)
        found = [district for name, district in self.districts.items() if plain_key(name) == plain]
        return found[0] if len(found) == 1 else None


class Gazetteer:
    def __init__(self, data: dict, aliases: dict, conversion: dict) -> None:
        newest = data['newest']
        self.provinces: list[Province] = []
        for item in data['provinces']:
            names = item['names'] + aliases['provinces'].get(item['code'], [])
            province = Province(item['code'], bare_name(item['name']), {bare_key(name) for name in names})
            province.aliases = {bare_key(old): bare_key(new) for old, new in
                                aliases['districts'].get(item['code'], {}).items()}
            province.full_name = canonical(item['name'])
            current = [bare_key(unit['name']) for unit in item['districts'] if unit['last_seen'] == newest]
            province.shared = {key for key in current if current.count(key) > 1}
            for unit in item['districts']:
                key = bare_key(unit['name'])
                if key in province.shared:
                    key = f"{unit_type(unit['name'])} {key}"
                district = province.districts.setdefault(key, District(bare_name(unit['name']), province))
                district.units.append((canonical(unit['name']), unit['last_seen']))
                # District codes always refer to the final three-level system.
                if unit['last_seen'] == newest:
                    district.code = unit['code']
                elif district.code is None and 'successor' in unit:
                    district.code = unit['successor']['code']
                for code, name, stamp in unit['wards']:
                    wards = district.wards[bare_key(name)]
                    if not any(ward.code == code and ward.full_name == name for ward in wards):
                        wards.append(Ward(code, bare_name(name), name, stamp))
            self.provinces.append(province)
        self._provinces = {key: province for province in self.provinces for key in province.keys}
        self._plain_provinces = {plain_key(key): province for key, province in self._provinces.items()}
        self.districts: dict[tuple[str, ...], list[District]] = defaultdict(list)
        for province in self.provinces:
            for district in province.districts.values():
                self.districts[tuple(accent_key(district.name).split())].append(district)
            for old, new in province.aliases.items():
                if new in province.districts and old not in province.districts:
                    self.districts[tuple(old.split())].append(province.districts[new])
        self.max_district_words = max(map(len, self.districts))
        self.max_ward_words = max(len(key.split()) for province in self.provinces
                                  for district in province.districts.values() for key in district.wards)
        self.province_words = {tuple(key.split()): province for key, province in self._provinces.items()}
        self.max_province_words = max(map(len, self.province_words))
        self.current: dict[str, tuple[str, dict[str, str]]] = {}
        self.current_codes: dict[str, str] = {}
        self.new_wards: dict[str, tuple[str, str, str]] = {}  # code -> (name, full name, province key)
        for item in data['current']:
            self.current[bare_key(item['name'])] = (bare_name(item['name']),
                                                    {bare_key(name): bare_name(name) for _, name in item['wards']})
            self.current_codes[bare_key(item['name'])] = item['code']
            for code, name in item['wards']:
                self.new_wards[code] = (bare_name(name), canonical(name), bare_key(item['name']))
        self.current_names = {bare_key(item['name']): canonical(item['name']) for item in data['current']}
        self.conversion: dict[str, list[str]] = conversion['wards']
        self.history: dict[str, str] = conversion['history']

        # "Phường Xuân Trường - Đà Lạt" is also written without its suffix.
        for _, wards in self.current.values():
            for name in [name for name in wards.values() if ' - ' in name]:
                wards.setdefault(bare_key(name.split(' - ')[0]), name)
        # Province that holds an old province since 01/07/2025.
        self.successor = {key: key for key in self.current}
        for new, olds in aliases['merged_provinces'].items():
            for old in olds:
                self.successor[bare_key(old)] = bare_key(new)

    def is_current_ward(self, province: Province, ward: str) -> bool:
        """The name also belongs to a ward created on 01/07/2025, so it may not mean the old ward."""
        new = self.successor.get(bare_key(province.name))
        return new is None or bare_key(ward) in self.current[new][1]

    def find_province(self, text: str) -> Province | None:
        return self._provinces.get(bare_key(text)) or self._plain_provinces.get(plain_key(bare_key(text)))

    def find_current(self, province: str, ward: str) -> tuple[str, str] | None:
        """Two-level address since 01/07/2025."""
        item = self.current.get(bare_key(province))
        name = item[1].get(bare_key(ward)) if item else None
        return (item[0], name) if name else None


@lru_cache(maxsize=1)
def load() -> Gazetteer:
    return Gazetteer(json.loads((DATA / 'gazetteer.json').read_text(encoding='utf-8')),
                     json.loads((DATA / 'aliases.json').read_text(encoding='utf-8')),
                     json.loads((DATA / 'conversion.json').read_text(encoding='utf-8')))
