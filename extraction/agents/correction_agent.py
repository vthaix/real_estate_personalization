"""Record validation failures for later rule review."""
from __future__ import annotations


class CorrectionAgent:
    def propose(self, source_id: str, errors: list[dict]) -> list[dict]:
        return [{'source_id': source_id, 'error': error, 'status': 'needs_rule_review'} for error in errors]
