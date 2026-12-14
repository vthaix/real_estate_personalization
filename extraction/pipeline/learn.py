"""Review the saved candidate queue independently of raw extraction."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from real_estate_personalization.extraction.agents.candidate_gatekeeper import CandidateGatekeeper
from real_estate_personalization.extraction.agents.rule_learning_agent import RuleLearningAgent
from real_estate_personalization.extraction.memory.rule_memory import RuleMemory
from real_estate_personalization.extraction.pipeline.candidate import load_candidates, save_candidates


def learn_batch(candidates: list[dict[str, Any]], memory: RuleMemory, fields: dict,
                gatekeeper: Any | None, min_sources: int, min_confidence: float,
                confidence_policy: dict[str, Any],
                max_reviews: int | None = None,
                checkpoint: Callable[[], None] | None = None,
                promote: bool = True,
                priority_ids: set[str] | None = None) -> tuple[list[dict], list[str], int]:
    learner = RuleLearningAgent(memory, fields, min_sources, min_confidence, confidence_policy)
    errors: list[str] = []
    reviewed = 0
    if gatekeeper is not None:
        review_order = (sorted(candidates, key=lambda item: item['candidate_id'] not in priority_ids)
                        if priority_ids else candidates)
        for item in review_order:
            if item['status'] != 'pending' or item.get('proposal'):
                continue
            if max_reviews is not None and reviewed >= max_reviews:
                break
            try:
                decision = gatekeeper.decide(item, learner.fields)
                reviewed += 1
                if not isinstance(decision, dict):
                    raise ValueError('LLM response must be a JSON object')
                decision.pop('confidence', None)
                item['llm_decision'] = dict(decision)
                if decision.get('decision') == 'REJECT':
                    item['status'] = 'rejected'
                    item['reason'] = str(decision.get('reason', ''))
                elif learner.validate_decision(item, decision):
                    item['proposal'] = {key: decision[key] for key in
                                        ('decision', 'field', 'keyword', 'value', 'normalizer')}
                else:
                    item['status'] = 'needs_review'
                    item['last_error'] = 'LLM proposal failed local validation'
                if checkpoint is not None and reviewed % 10 == 0:
                    learner.update_confidence(candidates)
                    checkpoint()
            except Exception as exc:
                # Local LLM outage is visible and candidates remain retryable.
                errors.append(f"{item['candidate_id']}: {type(exc).__name__}: {exc}")
                if checkpoint is not None:
                    learner.update_confidence(candidates)
                    checkpoint()
                break
    learner.update_confidence(candidates)
    learned = learner.learn(candidates) if promote else []
    if checkpoint is not None:
        checkpoint()
    return learned, errors, reviewed


def learn_queue(root: str | Path, candidate_path: str | Path | None = None,
                gatekeeper: Any | None = None, model: str = 'qwen3:4b',
                min_sources: int = 2, min_confidence: float = 0.90,
                max_reviews: int | None = None, llm_timeout: float = 120,
                promote: bool = True, retry_needs_review: bool = False) -> dict[str, Any]:
    root = Path(root)
    path = Path(candidate_path) if candidate_path else root / 'data' / 'candidates' / 'candidates.jsonl'
    if not path.is_file():
        raise FileNotFoundError(f'Candidate queue missing: {path}. Run extract first.')
    fields = json.loads((root / 'schemas' / 'fields.json').read_text(encoding='utf-8'))['fields']
    confidence_policy = json.loads((root / 'schemas' / 'confidence_policy.json').read_text(encoding='utf-8'))
    memory = RuleMemory(root / 'rules' / 'modules', fields)
    candidates = load_candidates(path)
    priority_ids: set[str] = set()
    if retry_needs_review:
        for item in candidates:
            if item.get('status') == 'needs_review':
                priority_ids.add(item['candidate_id'])
                item['status'] = 'pending'
                item.pop('proposal', None)
                item.pop('llm_decision', None)
                item.pop('last_error', None)
                item.pop('score_evidence', None)
                item['conf'] = 0.0
    reviewer = gatekeeper if gatekeeper is not None else CandidateGatekeeper(model, timeout=llm_timeout)
    learned, errors, reviewed = learn_batch(
        candidates, memory, fields, reviewer, min_sources, min_confidence, confidence_policy,
        max_reviews=max_reviews, checkpoint=lambda: save_candidates(path, candidates),
        promote=promote, priority_ids=priority_ids)
    return {'reviewed_candidates': reviewed,
            'pending_candidates': sum(item['status'] == 'pending' for item in candidates),
            'learned_rules': len(learned), 'llm_errors': errors,
            'candidates': str(path), 'rule_modules': str(memory.directory)}


def promote_queue(root: str | Path, candidate_path: str | Path | None = None,
                  min_sources: int = 2, min_confidence: float = 0.90) -> dict[str, Any]:
    """Promote saved, locally valid proposals without contacting the LLM."""
    root = Path(root)
    path = Path(candidate_path) if candidate_path else root / 'data' / 'candidates' / 'candidates.jsonl'
    if not path.is_file():
        raise FileNotFoundError(f'Candidate queue missing: {path}. Run extract first.')
    fields = json.loads((root / 'schemas' / 'fields.json').read_text(encoding='utf-8'))['fields']
    confidence_policy = json.loads((root / 'schemas' / 'confidence_policy.json').read_text(encoding='utf-8'))
    memory = RuleMemory(root / 'rules' / 'modules', fields)
    candidates = load_candidates(path)
    learner = RuleLearningAgent(memory, fields, min_sources, min_confidence, confidence_policy)
    learner.update_confidence(candidates)
    learned = learner.learn(candidates)
    save_candidates(path, candidates)
    return {'learned_rules': len(learned), 'pending_proposals': sum(
        item.get('status') == 'pending' and bool(item.get('proposal')) for item in candidates),
        'candidates': str(path), 'rule_modules': str(memory.directory)}


def rescore_queue(root: str | Path, candidate_path: str | Path | None = None) -> dict[str, Any]:
    """Migrate stored proposals to the single, reproducible evidence score."""
    root = Path(root)
    path = Path(candidate_path) if candidate_path else root / 'data' / 'candidates' / 'candidates.jsonl'
    if not path.is_file():
        raise FileNotFoundError(f'Candidate queue missing: {path}. Run extract first.')
    fields = json.loads((root / 'schemas' / 'fields.json').read_text(encoding='utf-8'))['fields']
    confidence_policy = json.loads((root / 'schemas' / 'confidence_policy.json').read_text(encoding='utf-8'))
    candidates = load_candidates(path)
    learner = RuleLearningAgent(RuleMemory(root / 'rules' / 'modules', fields), fields,
                                confidence_policy=confidence_policy)
    learner.update_confidence(candidates)
    save_candidates(path, candidates)
    return {'candidates': str(path), 'rows': len(candidates),
            'scored': sum(item['conf'] > 0 for item in candidates)}
