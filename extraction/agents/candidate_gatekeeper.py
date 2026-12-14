"""Ollama reviews unmatched clauses and proposes reusable, bounded rule parts."""
from __future__ import annotations

import json
from urllib import request


class CandidateGatekeeper:
    def __init__(self, model: str = 'qwen3:4b', endpoint: str = 'http://127.0.0.1:11434/api/chat',
                 timeout: float = 120) -> None:
        self.model = model
        self.endpoint = endpoint
        self.timeout = timeout

    def decide(self, candidate: dict, fields: dict) -> dict:
        allowed = ', '.join(f"{name}:{spec['type']}" for name, spec in fields.items())
        prompt = ('Classify this unmatched Vietnamese real-estate clause. '
                  'Return one short JSON object only. Use decision ACCEPT or REJECT. '
                  'For ACCEPT include field, keyword, value and normalizer. '
                  'For REJECT include decision and reason. '
                  'Choose a field only from the allowed list. '
                  'Keyword and value must be different literal substrings of the clause. '
                  'Use normalizer integer, float, unit_sum or text as appropriate. '
                  'Do not output a confidence score. Reject ambiguity. '
                  'Use only the residual clause for keyword and value; context is background only.\n'
                  f'Allowed fields (name:type): {allowed}\n'
                  f'Residual clause: {candidate.get("residual_text", candidate["text"])}\n'
                  f'Context: {candidate["context"]}')
        body = json.dumps({'model': self.model, 'stream': False, 'format': 'json',
                           'think': False, 'options': {'temperature': 0, 'num_predict': 384},
                           'messages': [{'role': 'user', 'content': prompt}]}).encode('utf-8')
        req = request.Request(self.endpoint, body, {'Content-Type': 'application/json'})
        with request.urlopen(req, timeout=self.timeout) as response:
            payload = json.load(response)
        content = payload['message']['content']
        return json.loads(content)
