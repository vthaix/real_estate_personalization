"""Score extracted addresses against labelled samples (data/labeled/*sample*.csv)."""
from __future__ import annotations

import csv
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from real_estate_personalization.extraction.address.gazetteer import accent_key, bare_key
from real_estate_personalization.extraction.address.street import _street_name

FIELDS = ('province', 'district', 'ward', 'street', 'house_number', 'alley')
ABSENT, UNSURE = '-', '?'
SAMPLE_PATTERN = '*sample*.csv'
BOOTSTRAP, SEED = 1000, 20261124


def normalize(field: str, value: str) -> str:
    if field in {'province', 'district', 'ward'}:
        return bare_key(value)
    if field == 'street':
        return accent_key(_street_name(re.sub(r'^(?:đường|phố)\s+(?!số)', '', value.strip(), flags=re.I)))
    if field == 'house_number':
        return re.sub(r'(?<!\d)0+(?=\d)', '', re.sub(r'^số\s+', '', value.strip(), flags=re.I).upper().replace(' ', ''))
    return accent_key(value)


def outcome(field: str, true: str, predicted: str | None) -> str | None:
    """tp, fp (wrong or invented value), fn (missed), tn; None when the label cannot be used."""
    true = (true or '').strip()
    if not true or true == UNSURE:
        return None
    if true == ABSENT:
        return 'fp' if predicted else 'tn'
    if not predicted:
        return 'fn'
    accepted = {normalize(field, item) for item in true.split('|')}
    return 'tp' if normalize(field, predicted) in accepted else 'fp'


def ratio(part: float, whole: float) -> float | None:
    return round(part / whole, 4) if whole else None


def rates(items: Iterable[tuple[str, float]]) -> dict[str, float | None]:
    total: dict[str, float] = defaultdict(float)
    for name, weight in items:
        total[name] += weight
    # A wrong value where one exists both invents a value and misses the true one.
    present = total['tp'] + total['fn'] + total['wrong']
    given = total['tp'] + total['wrong'] + total['extra']
    return {'precision': ratio(total['tp'], given), 'recall': ratio(total['tp'], present),
            'accuracy': ratio(total['tp'] + total['tn'], sum(total.values()))}


def score(rows: list[dict[str, str]], predictions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {'labelled': 0, 'labelers': dict(Counter(
        row.get('labeler') or 'unknown' for row in rows if any(row.get(f'true_{f}') for f in FIELDS))), 'fields': {}}
    used = [row for row in rows if row['id'] in predictions and any(row.get(f'true_{f}') for f in FIELDS)]
    result['labelled'] = len(used)
    for field in FIELDS:
        items, errors = [], []
        for row in used:
            predicted = predictions[row['id']].get(field)
            true = (row.get(f'true_{field}') or '').strip()
            kind = outcome(field, true, predicted)
            if kind is None and field == 'ward' and predicted and true == UNSURE and outcome(
                    'district', row.get('true_district', ''), predictions[row['id']].get('district')) == 'fp':
                kind = 'fp'  # a ward of the wrong district is wrong even if the true ward is unknown
            if kind is None:
                continue
            if kind == 'fp':
                kind = 'extra' if true == ABSENT else 'wrong'
            items.append((row.get('stratum') or 'all', kind, float(row.get('weight') or 1)))
            if kind in {'wrong', 'extra', 'fn'}:
                errors.append({'id': row['id'], 'kind': kind, 'true': true, 'predicted': predicted})
        raw = Counter(kind for _, kind, _ in items)
        weighted = rates((kind, weight) for _, kind, weight in items)
        result['fields'][field] = {
            'n': len(items), 'counts': dict(raw), 'sample': rates((kind, 1.0) for _, kind, _ in items),
            'weighted': weighted, 'interval': bootstrap(items), 'errors': errors}
    return result


def bootstrap(items: list[tuple[str, str, float]]) -> dict[str, list[float] | None]:
    """95% interval; resamples inside each stratum to respect the sampling design."""
    strata: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for stratum, kind, weight in items:
        strata[stratum].append((kind, weight))
    generator = random.Random(SEED)
    samples: dict[str, list[float]] = {'precision': [], 'recall': []}
    for _ in range(BOOTSTRAP):
        drawn = [generator.choice(group) for group in strata.values() for _ in group]
        values = rates(drawn)
        for name, kept in samples.items():
            if values[name] is not None:
                kept.append(values[name])
    return {name: ([sorted(kept)[int(len(kept) * 0.025)], sorted(kept)[min(len(kept) - 1, int(len(kept) * 0.975))]]
                   if kept else None) for name, kept in samples.items()}


def read_samples(directory: Path) -> list[dict[str, str]]:
    rows: dict[str, dict[str, str]] = {}
    for path in sorted(directory.glob(SAMPLE_PATTERN)):
        with path.open(encoding='utf-8-sig', newline='') as stream:
            for row in csv.DictReader(stream):
                # A human label replaces an automatic one for the same listing.
                old = rows.get(row['id'])
                if old is None or is_automatic(old) or not is_automatic(row):
                    rows[row['id']] = row
    return list(rows.values())


def is_automatic(row: dict[str, str]) -> bool:
    return (row.get('labeler') or '').startswith(('ai-', 'llm:')) or not any(row.get(f'true_{f}') for f in FIELDS)


def as_markdown(result: dict[str, Any]) -> str:
    percent = lambda value: '–' if value is None else f'{value * 100:.1f}%'
    span = lambda value: '' if not value else f' ({value[0] * 100:.0f}–{value[1] * 100:.0f})'
    lines = [f"Tin có nhãn: {result['labelled']}; người gán: "
             + ', '.join(f'{name} {count}' for name, count in result['labelers'].items()), '',
             '| Trường | n | Precision (95%) | Recall (95%) | Sai | Thừa | Sót |', '|---|---:|---:|---:|---:|---:|---:|']
    for field, item in result['fields'].items():
        counts = item['counts']
        lines.append(f"| {field} | {item['n']} | {percent(item['weighted']['precision'])}{span(item['interval']['precision'])} | "
                     f"{percent(item['weighted']['recall'])}{span(item['interval']['recall'])} | {counts.get('wrong', 0)} | "
                     f"{counts.get('extra', 0)} | {counts.get('fn', 0)} |")
    return '\n'.join(lines)
