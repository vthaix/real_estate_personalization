"""Group candidate patterns and select evidence from independent listings."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict

from real_estate_personalization.extraction.pipeline.candidate_detector import CandidateDetector


def group_candidates(candidates: list[dict], splits: dict[str, str],
                     detector: CandidateDetector, max_examples: int = 5) -> list[dict]:
    groups = defaultdict(list)
    for item in candidates:
        if splits[item['source_id']] != 'train':
            continue
        skeleton = detector.skeleton(item)
        key = skeleton
        groups[key].append(item)
    result = []
    for skeleton, members in groups.items():
        by_source = {}
        for item in members:
            by_source.setdefault(item['source_id'], item)
        representatives = sorted(by_source.values(), key=lambda item: (len(item['residual_text']), item['candidate_id']))[:max_examples]
        group_key = json.dumps(skeleton, ensure_ascii=False)
        group_id = hashlib.sha256(group_key.encode('utf-8')).hexdigest()[:16]
        result.append({
            'group_id': group_id, 'allowed_fields': sorted(detector.fields), 'skeleton': skeleton,
            'candidate_count': len(members), 'source_count': len(by_source),
            'candidate_ids': [item['candidate_id'] for item in members],
            'examples': [{'candidate_id': item['candidate_id'], 'source_id': item['source_id'],
                          'text': item['text'], 'residual_text': item['residual_text']}
                         for item in representatives],
        })
    return sorted(result, key=lambda item: (-item['source_count'], -item['candidate_count'], item['group_id']))
