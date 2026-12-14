"""Learn JSON rules sequentially from raw records, without candidates or score gates."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from real_estate_personalization.extraction.address.street import LocationExtractor
from real_estate_personalization.extraction.agents.raw_rule_proposer import RawRuleProposer
from real_estate_personalization.extraction.agents.copilot_rule_proposer import CopilotRuleProposer
from real_estate_personalization.extraction.agents.rule_learning_agent import RuleLearningAgent
from real_estate_personalization.extraction.memory.rule_memory import RuleMemory
from real_estate_personalization.extraction.pipeline.run import load_records
from real_estate_personalization.extraction.agents.validation_agent import ValidationAgent
from real_estate_personalization.extraction.rules.rule_engine import RuleEngine


def learn_raw_file(input_path: str | Path, root: str | Path, *,
                   proposer: Any | None = None, provider: str = 'openai',
                   model: str | None = None,
                   llm_timeout: float = 120, max_records: int | None = None,
                   log_path: str | Path | None = None,
                   output_path: str | Path | None = None,
                   sync_output_only: bool = False) -> dict[str, Any]:
    """Learn, extract and checkpoint each record before moving to the next one."""
    root, input_path = Path(root), Path(input_path)
    if max_records is not None and max_records < 1:
        raise ValueError('max_records must be positive')
    if provider not in {'openai', 'copilot'}:
        raise ValueError(f'Unknown LLM provider: {provider}')
    fields = json.loads((root / 'schemas/fields.json').read_text(encoding='utf-8'))['fields']
    memory = RuleMemory(root / 'rules/modules', fields)
    validator = RuleLearningAgent(memory, fields)
    output_validator = ValidationAgent(fields)
    # Address fields come from the gazetteer, so the LLM neither sees nor proposes their rules.
    learnable = {name: spec for name, spec in fields.items() if spec.get('learnable', True)}
    location = LocationExtractor()
    if proposer is not None:
        reviewer = proposer
    elif provider == 'copilot':
        reviewer = CopilotRuleProposer(model=model, timeout=llm_timeout)
    else:
        reviewer = RawRuleProposer(model=model or 'gpt-6-sol', timeout=llm_timeout)
    records = load_records(input_path)
    input_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
    log_name = (f'{input_path.stem}.copilot.raw_rules.jsonl' if provider == 'copilot'
                else f'{input_path.stem}.raw_rules.jsonl')
    log = Path(log_path) if log_path else root / 'data/learning' / log_name
    model_name = getattr(reviewer, 'model', model)

    class LogMismatchError(ValueError):
        pass

    def read_completed(path: Path) -> set[int]:
        indexes: set[int] = set()
        if not path.exists():
            return indexes
        for line in path.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get('input_sha256') != input_hash or row.get('model') != model_name:
                raise LogMismatchError(f'Learning log does not match current raw input and model: {path}')
            indexes.add(row['index'])
        return indexes

    try:
        completed = read_completed(log)
    except LogMismatchError:
        if log_path is not None:
            raise ValueError(f'--log belongs to another input or model; choose a new log path: {log}') from None
        model_hash = hashlib.sha256(str(model_name).encode('utf-8')).hexdigest()[:8]
        log = log.with_name(f'{input_path.stem}.{provider}.{input_hash[:12]}.{model_hash}.raw_rules.jsonl')
        completed = read_completed(log)
    output_name = log.name.removesuffix('.raw_rules.jsonl') + '.structured.jsonl'
    output = Path(output_path) if output_path else root / 'data/output' / output_name
    output_indexes: set[int] = set()
    if output.exists():
        for line in output.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            index = row['source']['record_index']
            if (index < 0 or index >= len(records) or
                    row['id'] != records[index]['id'] or
                    row['raw_text'] != records[index]['text'] or
                    index in output_indexes):
                raise ValueError(f'Learning output does not match current raw input: {output}')
            output_indexes.add(index)
    if output_indexes - completed:
        raise ValueError(f'Learning output contains records absent from progress log: {output}')
    log.parent.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)

    def apply_rules(text: str, rules: list[dict[str, Any]]) -> tuple[dict, list[dict], list[dict]]:
        return location.apply(text, *RuleEngine(rules).apply(text))

    def extract_record(record: dict[str, Any]) -> dict[str, Any]:
        structured, evidence, warnings = apply_rules(record['text'], memory.list())
        errors = output_validator.validate(record['text'], structured, evidence)
        if errors:
            structured, evidence = {}, []
        return {'id': record['id'], 'source': record['source'], 'raw_text': record['text'],
                'structured': structured, 'evidence': evidence, 'validation': {'errors': errors, 'warnings': warnings},
                'candidate_ids': [], 'status': 'extracted' if structured else 'unresolved'}

    def append_row(stream: Any, row: dict[str, Any]) -> None:
        stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        stream.flush()
        os.fsync(stream.fileno())

    reviewed = learned = rejected = 0
    recovered = 0
    error = None
    with log.open('a', encoding='utf-8') as stream, output.open('a', encoding='utf-8') as output_stream:
        # Older learn runs wrote only a progress log. Rebuild their missing output
        # with the currently saved modules, without spending another LLM call.
        for index in sorted(completed - output_indexes):
            append_row(output_stream, extract_record(records[index]))
            output_indexes.add(index)
            recovered += 1
        if sync_output_only:
            return {'records': len(records), 'reviewed_records': 0, 'learned_rules': 0,
                    'rejected_proposals': 0, 'completed_records': len(completed),
                    'output_records': len(output_indexes), 'recovered_output_records': recovered,
                    'output': str(output), 'log': str(log),
                    'rule_modules': str(memory.directory), 'llm_error': None}
        for index, record in enumerate(records):
            if index in completed:
                continue
            if max_records is not None and reviewed >= max_records:
                break
            rules_before = memory.list()
            structured, evidence, _ = apply_rules(record['text'], rules_before)
            # Read the actual JSON files so the LLM sees the source of extraction rules.
            modules = [json.loads(path.read_text(encoding='utf-8'))
                       for path in sorted(memory.directory.glob('*.json'))
                       if path.stem.startswith('_') or path.stem in learnable]
            try:
                response = reviewer.propose(record, modules, learnable, structured, evidence)
                if not isinstance(response, dict) or not isinstance(response.get('rules'), list):
                    raise ValueError('LLM response must contain a rules array')
            except Exception as exc:
                error = f"record {index} ({record['id']}): {type(exc).__name__}: {exc}"
                break
            reviewed += 1
            accepted = []
            rejected_in_record = []
            for proposal in response['rules']:
                if not isinstance(proposal, dict):
                    rejected_in_record.append('proposal is not an object')
                    continue
                field = proposal.get('field')
                if field in structured or any(saved['field'] == field for saved in accepted):
                    rejected_in_record.append(f'{field}: field already extracted in this record')
                    continue
                decision = {**proposal, 'decision': 'ACCEPT'}
                checked = validator.validate_decision(
                    {'text': record['text'], 'residual_text': record['text']}, decision)
                if checked is None:
                    rejected_in_record.append(f'{field}: invalid or nonmatching proposal')
                    continue
                if any(rule['field'] == field and rule['regex'].casefold() == checked['regex'].casefold()
                       for rule in rules_before):
                    rejected_in_record.append(f'{field}: rule already exists')
                    continue
                # Existing evidence from another field must not be stolen by a new rule.
                from re import IGNORECASE, search
                match = search(checked['regex'], record['text'], IGNORECASE)
                if match is None or any(match.start() < item['end'] and match.end() > item['start']
                                        for item in evidence):
                    rejected_in_record.append(f'{field}: overlaps existing evidence')
                    continue
                rule_id = field + '_' + hashlib.sha256(checked['regex'].encode('utf-8')).hexdigest()[:10]
                rule = {'id': rule_id, 'field': field, 'regex': checked['regex'],
                        'normalizer': checked['normalizer'], 'enabled': True}
                try:
                    saved = memory.add(rule, [], [record['id']])
                except ValueError as exc:
                    rejected_in_record.append(f'{field}: {exc}')
                    continue
                accepted.append(saved)
                # A subsequent proposal in this same response sees the new rule's evidence.
                rules_before = memory.list()
                structured, evidence, _ = apply_rules(record['text'], rules_before)
            learned += len(accepted)
            rejected += len(rejected_in_record)
            # Log first: if output writing fails, a resume can reconstruct it
            # without repeating the LLM request or duplicating learned rules.
            append_row(stream, {'input_sha256': input_hash, 'index': index,
                                'source_id': record['id'], 'model': model_name,
                                'usage': getattr(reviewer, 'last_usage', {}),
                                'proposed': len(response['rules']),
                                'learned_rule_ids': [rule['id'] for rule in accepted],
                                'rejected': rejected_in_record})
            completed.add(index)
            append_row(output_stream, extract_record(record))
            output_indexes.add(index)
    return {'records': len(records), 'reviewed_records': reviewed, 'learned_rules': learned,
            'rejected_proposals': rejected, 'completed_records': len(completed),
            'output_records': len(output_indexes), 'recovered_output_records': recovered,
            'output': str(output), 'log': str(log),
            'rule_modules': str(memory.directory), 'llm_error': error}
