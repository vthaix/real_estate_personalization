"""Draw stratified samples and fill their labels automatically."""
from __future__ import annotations

import csv
import os
import random
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from real_estate_personalization.extraction.pipeline.evaluate import FIELDS, SAMPLE_PATTERN, SEED, read_samples

COLUMNS = ['id', 'url', 'batch', 'stratum', 'weight', 'warnings'] + [
    f'{kind}_{field}' for kind in ('pred', 'true') for field in FIELDS] + ['labeler', 'note', 'text_1500']


def stratum(row: dict[str, Any]) -> str:
    """Warnings and rare fields get their own strata, so a small sample still contains them."""
    if row['validation'].get('warnings'):
        return 'warning'
    if 'alley' in row['structured']:
        return 'alley'
    site = urlparse(row['source'].get('url') or '').netloc.casefold().removeprefix('www.') or 'unknown'
    return f'{site}:house_number' if 'house_number' in row['structured'] else site


def draw(rows: list[dict[str, Any]], size: int, seed: int = SEED) -> list[dict[str, Any]]:
    """At least 20 per stratum (or all of it); the rest proportional to stratum size."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in sorted(rows, key=lambda item: item['id']):
        groups[stratum(row)].append(row)
    floor = min(20, max(1, size // max(1, len(groups))))
    counts = {name: min(len(group), floor) for name, group in groups.items()}
    spare = {name: len(group) - counts[name] for name, group in groups.items()}
    remaining = max(0, min(size, len(rows)) - sum(counts.values()))
    total = sum(spare.values())
    for name in groups:
        counts[name] += min(spare[name], remaining * spare[name] // total) if total else 0
    generator = random.Random(seed)
    result = []
    for name, group in groups.items():
        for row in generator.sample(group, counts[name]):
            result.append({'row': row, 'stratum': name, 'weight': len(group) / counts[name]})
    generator.shuffle(result)
    return result


def write_sample(rows: list[dict[str, Any]], batch: str, directory: Path, size: int) -> Path | None:
    """Create a sheet of listings that are in no earlier sheet. Existing sheets are never changed."""
    path = directory / f'{batch}_sample_{size}.csv'
    known = {row['id'] for row in read_samples(directory)}
    fresh = [row for row in rows if row['id'] not in known]
    if path.exists() or not fresh:
        return None
    items = []
    for item in draw(fresh, size):
        row = item['row']
        items.append({'id': row['id'], 'url': row['source'].get('url') or '', 'batch': batch,
                      'stratum': f"{batch}/{item['stratum']}", 'weight': f"{item['weight']:.4f}",
                      'warnings': '; '.join(f"{w['type']}:{w['text']}" for w in row['validation'].get('warnings', [])),
                      **{f'pred_{field}': row['structured'].get(field, '') for field in FIELDS},
                      'text_1500': row['raw_text'][:1500]})
    save(path, items)
    return path


def save(path: Path, items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.csv.tmp')
    with temporary.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, COLUMNS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(items)
    os.replace(temporary, path)


def label_samples(directory: Path, texts: dict[str, str], labeler: Any, limit: int | None = None) -> dict[str, Any]:
    """Fill rows without labels; rows that already have a label are left alone. Resumable."""
    done, error = 0, None
    for path in sorted(directory.glob(SAMPLE_PATTERN)):
        with path.open(encoding='utf-8-sig', newline='') as stream:
            items = list(csv.DictReader(stream))
        for item in items:
            if any(item.get(f'true_{field}') for field in FIELDS):
                continue
            if limit is not None and done >= limit:
                return {'labelled': done, 'error': None}
            try:
                values = labeler.label(texts.get(item['id'], item['text_1500']))
            except Exception as exc:
                error = f"{item['id']}: {type(exc).__name__}: {exc}"
                break
            item.update({f'true_{field}': value for field, value in values.items()}, labeler=labeler.name)
            done += 1
            save(path, items)
        if error:
            break
    return {'labelled': done, 'error': error}
