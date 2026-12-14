"""Use GitHub Copilot CLI as an optional one-record rule proposer."""
from __future__ import annotations

import json
import subprocess
import tempfile

from real_estate_personalization.extraction.agents.raw_rule_proposer import build_prompt


def run_copilot(prompt: str, model: str | None, timeout: float) -> dict:
    """One non-interactive Copilot CLI call that must answer with a JSON object."""
    command = ['copilot', '-s', '--no-ask-user',
               '--no-custom-instructions', '--trust-folder']
    if model:
        command.extend(['--model', model])
    # An empty temporary folder avoids loading project instructions or granting file access.
    with tempfile.TemporaryDirectory(prefix='nckh-copilot-') as working_dir:
        try:
            result = subprocess.run(command, cwd=working_dir, input=prompt, capture_output=True,
                                    text=True, timeout=timeout, check=False)
        except FileNotFoundError as exc:
            raise RuntimeError('Copilot CLI missing; install @github/copilot') from exc
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f'Copilot CLI timed out after {timeout} seconds') from exc
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[:500]
        raise RuntimeError(f'Copilot CLI exited {result.returncode}: {detail}')
    output = result.stdout.strip()
    if output.startswith('```') and output.endswith('```'):
        output = output.split('\n', 1)[1].rsplit('```', 1)[0].strip()
    try:
        response = json.loads(output)
    except ValueError as exc:
        raise ValueError(f'Copilot CLI did not return one JSON object: {result.stdout[:160]!r}') from exc
    if not isinstance(response, dict):
        raise ValueError('Copilot CLI response must be a JSON object')
    return response


class CopilotRuleProposer:
    def __init__(self, model: str | None = None, timeout: float = 120) -> None:
        self.copilot_model = model
        self.model = f'copilot:{model or "default"}'
        self.timeout = timeout
        self.last_usage: dict = {}

    def propose(self, record: dict, modules: list[dict], fields: dict,
                structured: dict, evidence: list[dict]) -> dict:
        prompt = build_prompt(record, modules, fields, structured, evidence)
        response = run_copilot(prompt, self.copilot_model, self.timeout)
        if not isinstance(response.get('rules'), list):
            raise ValueError('Copilot CLI response must contain a rules array')
        return response
