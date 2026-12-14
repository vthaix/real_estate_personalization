"""Prepare Batch API requests offline and stage responses without promoting rules."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


INSTRUCTIONS = (
    'Analyze Vietnamese real-estate listing examples. Return one JSON object only. '
    'Choose decision PROPOSE, NO_RULE, or NEEDS_REVIEW. For PROPOSE return one field '
    'from allowed_fields, a literal keyword present in examples, example values with '
    'candidate_id, model_confidence from 0 to 1, and a brief reason. '
    'Reject metadata, ambiguous fields, and patterns that depend on one listing. '
    'Never invent a value, keyword, or field. This is a proposal for later validation, '
    'not a production rule.'
)


def prepare(groups_path: str | Path, output_path: str | Path, limit: int = 100,
            model: str = 'gpt-6.1-sol', min_sources: int = 2) -> int:
    if limit < 0 or min_sources < 1:
        raise ValueError('limit must be nonnegative and min_sources positive')
    groups = [json.loads(line) for line in Path(groups_path).read_text(encoding='utf-8').splitlines() if line.strip()]
    selected = [group for group in groups if group['source_count'] >= min_sources][:limit]
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8') as stream:
        for group in selected:
            prompt = {'group_id': group['group_id'],
                      'allowed_fields': group.get('allowed_fields', group.get('hint_fields', [])),
                      'examples': group['examples'],
                      'output_keys': ['decision', 'field', 'keyword', 'values',
                                      'model_confidence', 'reason']}
            request = {'custom_id': group['group_id'], 'method': 'POST',
                       'url': '/v1/responses', 'body': {
                           'model': model, 'reasoning': {'effort': 'low'},
                           'max_output_tokens': 1200,
                           'input': [{'role': 'developer', 'content': INSTRUCTIONS},
                                     {'role': 'user', 'content': json.dumps(prompt, ensure_ascii=False)}]}}
            stream.write(json.dumps(request, ensure_ascii=False) + '\n')
    return len(selected)


def _response_text(body: dict[str, Any]) -> str:
    parts = []
    for item in body.get('output', []):
        for content in item.get('content', []):
            if content.get('type') == 'output_text':
                parts.append(content.get('text', ''))
    return ''.join(parts)


def stage_results(results_path: str | Path, groups_path: str | Path,
                  output_path: str | Path) -> dict[str, int]:
    groups = {item['group_id']: item for line in Path(groups_path).read_text(encoding='utf-8').splitlines()
              if line.strip() for item in [json.loads(line)]}
    rows, statuses = [], {'valid': 0, 'needs_review': 0, 'api_error': 0}
    seen = set()
    for line in Path(results_path).read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        payload = json.loads(line)
        group_id = payload.get('custom_id')
        if group_id not in groups or group_id in seen:
            raise ValueError(f'Unknown or duplicate group ID: {group_id}')
        seen.add(group_id)
        response = payload.get('response') or {}
        body = response.get('body') or {}
        row = {'group_id': group_id, 'candidate_ids': groups[group_id]['candidate_ids'],
               'usage': body.get('usage', {}), 'proposal': None}
        if payload.get('error') or response.get('status_code') != 200:
            row['status'] = 'api_error'
            row['error'] = payload.get('error') or response.get('status_code')
        else:
            try:
                proposal = json.loads(_response_text(body))
                decision = proposal.get('decision')
                field = proposal.get('field')
                if (decision not in {'PROPOSE', 'NO_RULE', 'NEEDS_REVIEW'} or
                        (decision == 'PROPOSE' and field not in groups[group_id].get(
                            'allowed_fields', groups[group_id].get('hint_fields', [])))):
                    raise ValueError('Invalid decision or field')
                row['proposal'] = proposal
                row['status'] = 'valid' if decision == 'PROPOSE' else 'needs_review'
            except (ValueError, TypeError) as exc:
                row['status'] = 'needs_review'
                row['error'] = f'Invalid model JSON: {exc}'
        statuses[row['status']] += 1
        rows.append(row)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')
    return statuses


def main() -> None:
    parser = argparse.ArgumentParser(description='Offline OpenAI Batch preparation/result staging')
    subparsers = parser.add_subparsers(dest='command', required=True)
    create = subparsers.add_parser('prepare')
    create.add_argument('--groups', required=True)
    create.add_argument('--output', required=True)
    create.add_argument('--limit', type=int, default=100)
    create.add_argument('--model', default='gpt-6.1-sol')
    create.add_argument('--min-sources', type=int, default=2)
    stage = subparsers.add_parser('stage')
    stage.add_argument('--groups', required=True)
    stage.add_argument('--results', required=True)
    stage.add_argument('--output', required=True)
    args = parser.parse_args()
    if args.command == 'prepare':
        print(json.dumps({'requests': prepare(args.groups, args.output, args.limit,
                                               args.model, args.min_sources)}))
    else:
        print(json.dumps(stage_results(args.results, args.groups, args.output)))


if __name__ == '__main__':
    main()
