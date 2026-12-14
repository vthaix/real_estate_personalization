"""Extract JSON/JSONL with the current JSON rules and queue unknown text."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from real_estate_personalization.extraction.agents.correction_agent import CorrectionAgent
from real_estate_personalization.extraction.memory.experience_memory import ExperienceMemory
from real_estate_personalization.extraction.memory.rule_memory import RuleMemory
from real_estate_personalization.extraction.pipeline.candidate import load_candidates, merge_candidates, save_candidates
from real_estate_personalization.extraction.pipeline.candidate_detector import CandidateDetector
from real_estate_personalization.extraction.pipeline.extract import extract_batch


def load_records(path: str | Path) -> list[dict[str, Any]]:
    path = Path(path)
    if path.suffix.lower() == '.jsonl':
        raw = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    else:
        raw = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(raw, dict):
        for key in ('records', 'items', 'data'):
            if isinstance(raw.get(key), list):
                raw = raw[key]
                break
        else:
            raw = [raw]
    if not isinstance(raw, list):
        raise ValueError('Input must be a JSON object, array, or JSONL records')
    records = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f'Record {index} is not an object')
        content = next((item[key] for key in ('text', 'content', 'description', 'body')
                        if isinstance(item.get(key), str) and item[key].strip()), None)
        if content is None:
            raise ValueError(f'Record {index} has no text/content/description/body')
        mongo_id = item.get('_id')
        source_id = item.get('id') or (mongo_id.get('$oid') if isinstance(mongo_id, dict) else mongo_id)
        url = item.get('url')
        site = urlparse(str(url or '')).netloc.casefold().removeprefix('www.') or 'unknown'
        records.append({'id': str(source_id) if source_id is not None else f'{path.stem}:{index}',
                        'text': content, 'site': site, 'source': {'file': path.name, 'record_index': index,
                                                   'url': str(url) if url is not None else None}})
    return records


def extract_file(input_path: str | Path, root: str | Path,
                 output_path: str | Path | None = None,
                 candidate_path: str | Path | None = None,
                 streets: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    root = Path(root)
    fields = json.loads((root / 'schemas' / 'fields.json').read_text(encoding='utf-8'))['fields']
    memory = RuleMemory(root / 'rules' / 'modules', fields)
    detector = CandidateDetector(root / 'schemas' / 'candidate_policy.json', fields)
    records = load_records(input_path)
    output = Path(output_path) if output_path else root / 'data' / 'output' / (Path(input_path).stem + '.structured.json')
    default_candidates = root / 'data' / 'candidates' / 'candidates.jsonl'
    candidate_path = Path(candidate_path) if candidate_path else default_candidates
    final, new_candidates = extract_batch(records, memory.list(), fields, detector, streets)
    existing = load_candidates(candidate_path)
    stale = [item for item in existing if item.get('detector_version') != detector.policy['version']]
    if stale:
        archive_path = default_candidates.parent / 'archive' / 'previous_detectors.jsonl'
        save_candidates(archive_path, merge_candidates(load_candidates(archive_path), stale))
    current = [item for item in existing if item.get('detector_version') == detector.policy['version']]
    candidates = merge_candidates(current, new_candidates)
    fresh_ids = {item['candidate_id'] for item in new_candidates}
    current_sources = {record['id'] for record in records}
    for item in candidates:
        if (item['source_id'] in current_sources and item['candidate_id'] not in fresh_ids
                and item['status'] == 'pending'):
            item['status'] = 'covered'
    active_ids = {item['candidate_id'] for item in candidates
                  if item['status'] in {'pending', 'needs_review'}}
    for row in final:
        row['candidate_ids'] = [candidate_id for candidate_id in row['candidate_ids'] if candidate_id in active_ids]
        row['status'] = ('partial' if row['structured'] and row['candidate_ids'] else
                         'extracted' if row['structured'] else 'unresolved')
    experience = ExperienceMemory(root / 'data' / 'memory' / 'experiences.json')
    correction = CorrectionAgent()
    for row in final:
        for item in correction.propose(row['id'], row['validation']['errors']):
            experience.add(item)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({'schema_version': '1.0', 'records': final}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    save_candidates(candidate_path, candidates)
    return {'records': len(records), 'extracted': sum(bool(row['structured']) for row in final),
            'pending_candidates': sum(item['status'] == 'pending' for item in candidates),
            'output': str(output), 'candidates': str(candidate_path),
            'rule_modules': str(memory.directory)}
