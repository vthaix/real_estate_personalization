"""Ask an LLM for rule proposals directly from one raw listing and current modules."""
from __future__ import annotations

import json
import os
import random
import time
from urllib.error import HTTPError
from urllib import request


def build_prompt(record: dict, modules: list[dict], fields: dict,
                 structured: dict, evidence: list[dict]) -> str:
    return (
        'Analyze one Vietnamese real-estate listing and the currently enabled JSON rule modules. '
        'Return exactly one JSON object with key "rules", an array (empty if no useful new rule). '
        'Each rule must have field, keyword, value, normalizer. '
        'A rule must capture a value literally present in raw_text and generalize its number using the module learning templates. '
        'Only propose information not already extracted by current rules. '
        'Do not infer absent values, copy an existing rule, or make a rule from listing metadata, phone numbers, or financing examples. '
        'For numeric values, use the exact number or money phrase from raw_text. '
        'Use only field names and normalizers compatible with fields_schema. '
        'A keyword must be a distinct literal substring near the value in raw_text. '
        'Do not return confidence. Return {"rules": []} when unsure.\n'
        + json.dumps({'fields_schema': fields, 'modules': modules, 'raw_text': record['text'],
                      'currently_extracted': structured, 'evidence': evidence}, ensure_ascii=False)
    )


class RawRuleProposer:
    def __init__(self, model: str = 'gpt-6-sol',
                 endpoint: str = 'https://api.openai.com/v1/responses',
                 timeout: float = 120) -> None:
        self.model = model
        self.endpoint = endpoint
        self.timeout = timeout
        self.last_usage: dict = {}

    def propose(self, record: dict, modules: list[dict], fields: dict,
                structured: dict, evidence: list[dict]) -> dict:
        prompt = build_prompt(record, modules, fields, structured, evidence)
        api_key = os.environ.get('OPENAI_API_KEY')
        if not api_key:
            raise RuntimeError('OPENAI_API_KEY is required for learn --input')
        output_schema = {
            'type': 'object',
            'properties': {'rules': {
                'type': 'array',
                'items': {'type': 'object',
                          'properties': {
                              'field': {'type': 'string'},
                              'keyword': {'type': 'string'},
                              'value': {'type': 'string'},
                              'normalizer': {'type': 'string',
                                             'enum': ['integer', 'float', 'unit_sum', 'text']}},
                          'required': ['field', 'keyword', 'value', 'normalizer'],
                          'additionalProperties': False}}},
            'required': ['rules'],
            'additionalProperties': False,
        }
        body = json.dumps({
            'model': self.model,
            'input': [{'role': 'user', 'content': prompt}],
            'reasoning': {'effort': 'low'},
            'max_output_tokens': 2048,
            'store': False,
            'text': {'format': {'type': 'json_schema', 'name': 'raw_rule_proposals',
                                'strict': True, 'schema': output_schema}},
        }).encode('utf-8')
        req = request.Request(self.endpoint, body, {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
        })
        elapsed_wait = 0.0
        for attempt in range(3):
            try:
                with request.urlopen(req, timeout=self.timeout) as response:
                    payload = json.load(response)
                break
            except HTTPError as exc:
                try:
                    detail = json.loads(exc.read().decode('utf-8'))
                except (UnicodeDecodeError, ValueError):
                    detail = {}
                api_error = detail.get('error') if isinstance(detail, dict) else None
                api_error = api_error if isinstance(api_error, dict) else {}
                code = api_error.get('code') or 'unknown'
                kind = api_error.get('type') or 'unknown'
                message = api_error.get('message') or exc.reason
                request_id = exc.headers.get('x-request-id') if exc.headers else None
                retry_after = exc.headers.get('Retry-After') if exc.headers else None
                label = (f'OpenAI HTTP {exc.code}: code={code}, type={kind}, '
                         f'message={message}' + (f', request_id={request_id}' if request_id else ''))
                temporary = ((exc.code == 429 and kind == 'rate_limit_error'
                              and code in {'rate_limit_exceeded', 'slow_down'})
                             or (exc.code == 503 and code == 'server_is_overloaded'))
                if not temporary or attempt == 2:
                    raise RuntimeError(label) from exc
                try:
                    server_delay = float(retry_after) if retry_after is not None else None
                except ValueError:
                    server_delay = None
                delay = ((server_delay if server_delay is not None and server_delay >= 0
                          else min(2 ** attempt, 4)) + random.uniform(0.1, 0.3))
                if elapsed_wait + delay > 30:
                    raise RuntimeError(label + f', retry_after={retry_after}; retry later') from exc
                time.sleep(delay)
                elapsed_wait += delay
        if payload.get('status') != 'completed':
            raise RuntimeError(f"OpenAI response did not complete: {payload.get('status')}")
        parts = []
        for item in payload.get('output', []):
            for content in item.get('content', []):
                if content.get('type') == 'refusal':
                    raise RuntimeError('OpenAI refused the rule proposal')
                if content.get('type') == 'output_text':
                    parts.append(content['text'])
        if not parts:
            raise RuntimeError('OpenAI returned no structured output')
        self.last_usage = payload.get('usage') or {}
        return json.loads(''.join(parts))
