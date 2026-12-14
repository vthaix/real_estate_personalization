"""Persistent, deduplicated queue for text not covered by active rules."""
from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any


def candidate_conf(item: dict[str, Any]) -> float:
    """Return the single evidence score, using zero for unscored candidates."""
    value = item.get('conf', 0.0)
    if isinstance(value, bool):
        return 0.0
    try:
        score = float(value)
    except (TypeError, ValueError):
        return 0.0
    return score if math.isfinite(score) and 0 <= score <= 1 else 0.0


def load_candidates(path: str | Path) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    for line_number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f'Invalid candidate JSONL line {line_number}') from exc
    return rows


def save_candidates(path: str | Path, candidates: list[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=f'.{path.name}.', delete=False) as stream:
            temporary = stream.name
            for item in candidates:
                item['conf'] = candidate_conf(item)
                stream.write(json.dumps(item, ensure_ascii=False) + '\n')
        os.replace(temporary, path)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)


def merge_candidates(existing: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {item['candidate_id']: item for item in existing}
    for item in new:
        by_id.setdefault(item['candidate_id'], item)
    return list(by_id.values())
