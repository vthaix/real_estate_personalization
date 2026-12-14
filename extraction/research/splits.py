"""Deterministic listing-level research splits with a site holdout."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urlparse


def site_of(url: str | None) -> str:
    return urlparse(url or '').netloc.casefold().removeprefix('www.') or 'unknown'


def content_hash(text: str) -> str:
    normalized = re.sub(r'\s+', ' ', text).strip().casefold()
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def build_manifest(records: list[dict], train_site: str = 'bds.com.vn',
                   external_site: str = 'radanhadat.vn', seed: str = 'rule-study-v1') -> list[dict]:
    grouped: dict[str, list[dict]] = {}
    for record in records:
        grouped.setdefault(content_hash(record['text']), []).append(record)
    manifest = []
    for digest, copies in grouped.items():
        sites = {record['site'] for record in copies}
        if external_site in sites:
            split = 'external_test'
        elif sites != {train_site}:
            split = 'excluded_other_site'
        else:
            score = int(hashlib.sha256(f'{seed}:{digest}'.encode('utf-8')).hexdigest()[:12], 16) / 0xFFFFFFFFFFFF
            split = 'train' if score < .70 else 'validation' if score < .85 else 'in_domain_test'
        for record in copies:
            row = {'source_id': record['id'], 'url': record['url'], 'site': record['site'],
                   'content_hash': digest, 'split': split, 'split_seed': seed,
                   'dataset_version': record['dataset_version']}
            if record['site'] != external_site and split == 'external_test':
                row['excluded_from_learning'] = True
            manifest.append(row)
    return sorted(manifest, key=lambda item: item['source_id'])
