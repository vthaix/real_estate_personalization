"""Queue every uncovered text span without field-specific candidate rules."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any


class CandidateDetector:
    def __init__(self, policy_path: str | Path, fields: dict[str, Any]) -> None:
        self.policy = json.loads(Path(policy_path).read_text(encoding='utf-8'))
        self.fields = fields
        self.number = re.compile(self.policy['number_regex'])
        self.separators = set(self.policy['separators'])
        self.max_chars = int(self.policy['max_segment_chars'])
        self.context_chars = int(self.policy['context_chars'])
        if self.max_chars < 20 or self.context_chars < 0:
            raise ValueError('Invalid residual segmentation policy')

    def segments(self, text: str) -> list[tuple[int, int]]:
        """Split for prompt size only; never decide which fields are interesting."""
        boundaries = {0, len(text)}
        for index, char in enumerate(text):
            if char in self.separators:
                if (char == ',' and index and index + 1 < len(text)
                        and text[index - 1].isdigit() and text[index + 1].isdigit()):
                    continue
                boundaries.update((index, index + 1))
            elif char == '.' and index + 1 < len(text) and text[index + 1].isspace():
                boundaries.update((index, index + 1))
        result = []
        ordered = sorted(boundaries)
        trim_chars = self.separators | {'.'}
        for left, right in zip(ordered, ordered[1:]):
            while left < right:
                cut = min(right, left + self.max_chars)
                if cut < right:
                    whitespace = max(text.rfind(' ', left + 1, cut + 1),
                                     text.rfind('\t', left + 1, cut + 1))
                    if whitespace > left:
                        cut = whitespace
                start = left
                end = cut
                while start < end and (text[start].isspace() or text[start] in trim_chars):
                    start += 1
                while end > start and (text[end - 1].isspace() or text[end - 1] in trim_chars):
                    end -= 1
                if start < end:
                    result.append((start, end))
                left = cut + 1 if cut < right and text[cut].isspace() else cut
        return result

    def find(self, record: dict[str, Any], evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
        text = record['text']
        found = []
        for start, end in self.segments(text):
            clause = text[start:end]
            residual = list(clause)
            local_fields = set()
            for item in evidence:
                left, right = max(start, item['start']), min(end, item['end'])
                if left < right:
                    residual[left - start:right - start] = ' ' * (right - left)
                    local_fields.add(item['field'])
            remaining = ''.join(residual).strip()
            if not remaining or not any(char.isalnum() for char in remaining):
                continue
            key = f"{record['id']}:{start}:{end}:{clause.casefold()}"
            found.append({
                'candidate_id': hashlib.sha256(key.encode('utf-8')).hexdigest()[:16],
                'source_id': record['id'], 'site': record.get('site', 'unknown'),
                'start': start, 'end': end, 'text': clause, 'residual_text': remaining,
                'context': text[max(0, start - self.context_chars):min(len(text), end + self.context_chars)],
                'matched_fields': sorted(local_fields),
                'reason_code': 'uncovered_text', 'status': 'pending', 'conf': 0.0,
                'detector_version': self.policy['version'],
            })
        return found

    def skeleton(self, candidate: dict[str, Any]) -> str:
        residual = ' '.join(candidate['residual_text'].casefold().split())
        return self.number.sub('<number>', residual)
