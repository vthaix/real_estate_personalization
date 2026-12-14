"""Extract a batch with the current rule snapshot."""
from __future__ import annotations

from typing import Any

from real_estate_personalization.extraction.address.street import LocationExtractor
from real_estate_personalization.extraction.agents.validation_agent import ValidationAgent
from real_estate_personalization.extraction.pipeline.candidate_detector import CandidateDetector
from real_estate_personalization.extraction.rules.rule_engine import RuleEngine


def extract_batch(records: list[dict[str, Any]], rules: list[dict[str, Any]], fields: dict[str, Any], detector: CandidateDetector,
                  streets: dict[str, dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    engine = RuleEngine(rules)
    validator = ValidationAgent(fields)
    location = LocationExtractor(streets)
    output = []
    candidates = []
    for record in records:
        structured, evidence = engine.apply(record['text'])
        structured, evidence, warnings = location.apply(record['text'], structured, evidence)
        errors = validator.validate(record['text'], structured, evidence)
        if errors:
            structured = {}
            evidence = []
        unknown = detector.find(record, evidence)
        candidates.extend(unknown)
        output.append({'id': record['id'], 'source': record['source'], 'raw_text': record['text'],
                       'structured': structured, 'evidence': evidence, 'validation': {'errors': errors, 'warnings': warnings},
                       'candidate_ids': [item['candidate_id'] for item in unknown],
                       'status': ('partial' if structured and unknown else 'extracted' if structured else 'unresolved')})
    return output, candidates
