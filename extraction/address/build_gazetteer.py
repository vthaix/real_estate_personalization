"""Build the offline administrative gazetteer used by the address resolver.

Network access happens only here; extraction reads data/admin/gazetteer.json.

Sources
- provinces.open-api.vn v1: final three-level system (63 provinces, before 01/07/2025).
- provinces.open-api.vn v2: current two-level system (34 provinces).
- daohoangson/dvhcvn at pinned commits: snapshots saved at the time, which still hold
  merged units (Quận 2, Quận 9, Kỳ Sơn, ...). Repository licence: GPL-3.0.

The NSO service (danhmuchanhchinh.nso.gov.vn) was evaluated and rejected for history: after
the 2025 reform its past dates miss 7 provinces and attach current units to old parents.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

API = 'https://provinces.open-api.vn/api'
HISTORY = 'https://raw.githubusercontent.com/daohoangson/dvhcvn/{commit}/data/dvhcvn.json'
# Newest first: the first snapshot that has a unit supplies its spelling.
COMMITS = (('2024-12', '39a8c0638e92078d922bc5471c19e29fefdc8d6d'),
           ('2024-05', 'e503f1375e06e9ad375fd3696d01df07ce7e4f69'),
           ('2023-04', '9ce1ab57a41bb056d6d3e77cbc9e2c561ff18ec5'),
           ('2021-11', '8c9bf729baf2e3e1561bd1dc76ef3bff279bebc1'),
           ('2020-12', '82a1fa4b98d92d0a38645725074b9937f50a1936'),
           ('2019-10', '2f06b9214c61a7bc30a25dc70973cdc346bc7c3f'))
NEWEST = '2025-06'
Units = list[tuple[str, str, list[tuple[str, str, list[tuple[str, str]]]]]]


def download(url: str, path: Path, attempts: int = 4) -> Any:
    if not path.exists():
        for attempt in range(1, attempts + 1):
            try:
                with urllib.request.urlopen(url, timeout=120) as response:
                    payload = response.read()
                break
            except OSError:
                if attempt == attempts:
                    raise
                time.sleep(3 * attempt)
        json.loads(payload)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    return json.loads(path.read_text(encoding='utf-8'))


def tidy(name: str) -> str:
    return ' '.join(name.split())


def from_api(data: list[dict[str, Any]]) -> Units:
    return [(f"{p['code']:02d}", tidy(p['name']),
             [(f"{d['code']:03d}", tidy(d['name']),
               [(f"{w['code']:05d}", tidy(w['name'])) for w in d['wards']])
              for d in p['districts']]) for p in data]


def from_history(data: dict[str, Any]) -> Units:
    return [(p['level1_id'], tidy(p['name']),
             [(d['level2_id'], tidy(d['name']),
               [(w['level3_id'], tidy(w['name'])) for w in d['level3s']])
              for d in p['level2s']]) for p in data['data']]


def build(snapshots: list[tuple[str, Units]]) -> list[dict[str, Any]]:
    """Union of snapshots, newest first. A district is one (code, name) pair.

    A code alone is not a key: 769 was Quận 2 and then became Thành phố Thủ Đức.
    """
    newest = snapshots[0][0]
    provinces: dict[str, dict[str, Any]] = {}
    for stamp, units in snapshots:
        for code, name, districts in units:
            province = provinces.setdefault(code, {'code': code, 'name': name, 'names': [],
                                                   'districts': {}})
            if name not in province['names']:
                province['names'].append(name)
            for district_code, district_name, wards in districts:
                district = province['districts'].setdefault(
                    (district_code, district_name),
                    {'code': district_code, 'name': district_name, 'last_seen': stamp, 'wards': {}})
                for ward in wards:
                    district['wards'].setdefault(ward, stamp)
    for province in provinces.values():
        # Wards keep their code when a district is merged, so they identify the successor.
        current = {code: district for district in province['districts'].values()
                   if district['last_seen'] == newest
                   for (code, _), stamp in district['wards'].items() if stamp == newest}
        for district in province['districts'].values():
            if district['last_seen'] != newest:
                votes = Counter((current[code]['code'], current[code]['name'])
                                for code in {code for code, _ in district['wards']} if code in current)
                if votes:
                    successor = votes.most_common(1)[0][0]
                    district['successor'] = {'code': successor[0], 'name': successor[1]}
            district['wards'] = [[code, name, stamp] for (code, name), stamp in district['wards'].items()]
        province['districts'] = list(province['districts'].values())
    return list(provinces.values())


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description='Download sources and build the gazetteer')
    parser.add_argument('--cache', type=Path, required=True, help='Directory for downloaded sources')
    parser.add_argument('--output', type=Path, default=root / 'data/admin/gazetteer.json')
    args = parser.parse_args()
    snapshots = [(NEWEST, from_api(download(f'{API}/v1/?depth=3', args.cache / 'v1.json')))]
    for stamp, commit in COMMITS:
        snapshots.append((stamp, from_history(download(HISTORY.format(commit=commit),
                                                       args.cache / f'{commit}.json'))))
    for stamp, units in snapshots:
        wards = sum(len(d[2]) for p in units for d in p[2])
        if len(units) != 63 or wards < 9500:
            raise ValueError(f'Snapshot {stamp} is incomplete: {len(units)} provinces, {wards} wards')
        print(stamp, len(units), 'provinces', sum(len(p[2]) for p in units), 'districts', wards, 'wards')
    current = download(f'{API}/v2/?depth=2', args.cache / 'v2.json')
    if len(current) != 34:
        raise ValueError(f'Expected 34 current provinces, got {len(current)}')
    data = {'sources': {'three_level': f'{API}/v1/', 'two_level': f'{API}/v2/',
                        'history': [HISTORY.format(commit=commit) for _, commit in COMMITS]},
            'newest': NEWEST, 'provinces': build(snapshots),
            'current': [{'code': f"{p['code']:02d}", 'name': tidy(p['name']),
                         'wards': [[f"{w['code']:05d}", tidy(w['name'])] for w in p['wards']]}
                        for p in current]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n',
                           encoding='utf-8')
    districts = [d for p in data['provinces'] for d in p['districts']]
    print(f"{args.output}: {len(districts)} districts, {sum(len(d['wards']) for d in districts)} wards, "
          f"{sum('successor' in d for d in districts)} with a successor")


if __name__ == '__main__':
    main()
