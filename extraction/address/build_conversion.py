"""Build data/admin/conversion.json: old ward (before 01/07/2025) -> new ward(s).

Sources
- provinces.open-api.vn v2 `/w/{code}/to-legacies/`: matched by code; used as the main source.
- tranngocminhhieu/vietnamadminunits (MIT): cross-check, and older ward names merged before 2025.

A ward for which the two sources disagree keeps the union of both answers, so it stays ambiguous
instead of being guessed. Run after build_gazetteer.py.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from real_estate_personalization.extraction.address.build_gazetteer import API, download
from real_estate_personalization.extraction.address.gazetteer import DATA, plain_key

COMMIT = '7fac8c45805aad9916b17237c54baf4502303b93'
REPOSITORY = 'https://raw.githubusercontent.com/tranngocminhhieu/vietnamadminunits/{commit}/data/'
PAIRS = 'interim/convert_legacy_2025_simple.csv'
ALIASES = 'alias_keywords/legacy/alias_ward.csv'
MIN_AGREEMENT = 0.99


def fetch_text(url: str, path: Path) -> str:
    import urllib.request
    if not path.exists():
        with urllib.request.urlopen(url, timeout=120) as response:
            path.write_bytes(response.read())
    return path.read_text(encoding='utf-8-sig')


def squash(text: str) -> str:
    """The key format of the alias file: no accents, spaces or punctuation."""
    return re.sub(r'\W+', '', plain_key(text))


def main() -> None:
    parser = argparse.ArgumentParser(description='Download sources and build the ward conversion table')
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=DATA / 'conversion.json')
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    gazetteer = json.loads((DATA / 'gazetteer.json').read_text(encoding='utf-8'))
    old = {code: (ward, district['name'], province['name']) for province in gazetteer['provinces']
           for district in province['districts'] for code, ward, stamp in district['wards']
           if stamp == gazetteer['newest']}
    new = {code for province in gazetteer['current'] for code, _ in province['wards']}
    folder = args.cache / 'legacies'

    def legacies(code: str) -> list[dict[str, Any]]:
        return download(f'{API}/v2/w/{int(code)}/to-legacies/', folder / f'{int(code)}.json')

    first: dict[str, set[str]] = defaultdict(set)
    with ThreadPoolExecutor(4) as pool:
        for code, items in zip(sorted(new), pool.map(legacies, sorted(new))):
            for item in items:
                first[f"{item['code']:05d}"].add(code)
    base = REPOSITORY.format(commit=COMMIT)
    second: dict[str, set[str]] = defaultdict(set)
    by_name: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for row in csv.DictReader(fetch_text(base + PAIRS, args.cache / 'simple.csv').splitlines()):
        by_name[squash(row['province']), squash(row['district']), squash(row['ward'])].add(f"{int(row['newWardCode']):05d}")
        if row['wardCode']:
            second[f"{int(float(row['wardCode'])):05d}"].add(f"{int(row['newWardCode']):05d}")
    both = [code for code in old if first.get(code) and second.get(code)]
    agreement = sum(first[code] == second[code] for code in both) / len(both)
    if agreement < MIN_AGREEMENT:
        raise ValueError(f'Sources agree on only {agreement:.1%} of wards')
    wards = {code: sorted((first.get(code, set()) | second.get(code, set())) & new) for code in old}
    for code, targets in wards.items():
        if not targets:  # rows of the second source without a code
            ward, district, province = old[code]
            wards[code] = sorted(by_name.get((squash(province), squash(district), squash(ward)), set()) & new)
    missing = [code for code, targets in wards.items() if not targets]
    # Older names: province and district keys narrow "phuong1", the alias gives the 2025 ward.
    index: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for code, (ward, district, province) in old.items():
        index[squash(province), squash(district), squash(ward)].add(code)
    aliases: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for row in csv.DictReader(fetch_text(base + ALIASES, args.cache / 'alias_ward.csv').splitlines()):
        aliases[row['province_key'], row['district_key'], row['alias_keyword']] |= index.get(
            (row['province_key'], row['district_key'], row['ward_key']), set())
    history: dict[str, str] = {}
    outcome: Counter = Counter()
    for province in gazetteer['provinces']:
        for district in province['districts']:
            place = district.get('successor', district)['name']
            for code, ward, stamp in district['wards']:
                if code in old or code in history:
                    continue
                key = (squash(province['name']), squash(place), squash(ward))
                # The unit may only have changed its code; otherwise follow the recorded merger.
                found = index.get(key) or aliases.get(key, set())
                outcome['found' if len(found) == 1 else 'ambiguous' if found else 'unknown'] += 1
                if len(found) == 1:
                    history[code] = next(iter(found))
    data = {'sources': {'wards': f'{API}/v2/w/{{code}}/to-legacies/', 'cross_check': base + PAIRS, 'history': base + ALIASES},
            'agreement': round(agreement, 4), 'wards': wards, 'history': history}
    args.output.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    print(f'{args.output}: {len(wards)} old wards, agreement {agreement:.2%}, targets '
          f'{dict(Counter(map(len, wards.values())))}, without target {[old[code] for code in missing]}')
    print(f'Wards merged before 2025: {dict(outcome)}')


if __name__ == '__main__':
    main()
