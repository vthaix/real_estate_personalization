"""Learn JSON rules sequentially from raw records, without candidates or score gates.

Each record is first extracted with the current modules. Within the LLM limit, the
LLM labels the learnable fields the modules missed and proposes rules for them. A
proposed rule is saved only if it changes no correct value, and turns no missing
value into a wrong one, on every record labelled so far (regression check). The
next record is extracted with the updated modules. Once llm_limit records have
gone to the LLM, the rest are extracted with the modules alone.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from real_estate_personalization.extraction.address.street import LocationExtractor
from real_estate_personalization.extraction.agents.raw_rule_proposer import RawRuleProposer
from real_estate_personalization.extraction.agents.copilot_rule_proposer import CopilotRuleProposer
from real_estate_personalization.extraction.agents.rule_learning_agent import RuleLearningAgent
from real_estate_personalization.extraction.memory.rule_memory import RuleMemory
from real_estate_personalization.extraction.pipeline.annotate import annotate
from real_estate_personalization.extraction.pipeline.run import load_records
from real_estate_personalization.extraction.agents.validation_agent import ValidationAgent
from real_estate_personalization.extraction.rules.normalizer import normalize
from real_estate_personalization.extraction.rules.rule_engine import RuleEngine

NORMALIZER_FOR_TYPE = {'string': 'text', 'integer': 'integer', 'number': 'float', 'money': 'unit_sum'}
UNKNOWN = object()


def label_value(memory: RuleMemory, fields: dict[str, Any], field: str, value: Any, text: str) -> Any:
    """An LLM label as a normalized value; None means absent, UNKNOWN means unusable."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or value.strip().casefold() not in text.casefold():
        return UNKNOWN
    kind = NORMALIZER_FOR_TYPE.get(fields[field]['type'])
    rule = {'field': field, 'normalizer': kind, 'policy': memory.policy_for(field),
            'normalizer_config': memory.normalizer_config(field, kind)}
    try:
        return normalize(value, rule)
    except (TypeError, ValueError, KeyError):
        return UNKNOWN


def _state(got: Any, want: Any) -> str:
    if want is None:
        return 'ok' if got is None else 'wrong'
    if got is None:
        return 'missing'
    if isinstance(got, str) or isinstance(want, str):
        same = str(got).strip().casefold() == str(want).strip().casefold()
    else:
        same = abs(float(got) - float(want)) < 1e-9
    return 'ok' if same else 'wrong'


def with_rule(rules: list[dict[str, Any]], rule: dict[str, Any]) -> list[dict[str, Any]]:
    """Place a new rule where RuleMemory.list would: after its module's rules, modules by file name."""
    key = rule['field'] + '.json'
    index = next((i for i, item in enumerate(rules) if item['field'] + '.json' > key), len(rules))
    return rules[:index] + [rule] + rules[index:]


def regression_failures(rule: dict[str, Any], rules: list[dict[str, Any]],
                        labelled: list[tuple[str, str, dict[str, Any]]]) -> list[str]:
    """IDs of labelled records the new rule makes worse."""
    pattern = re.compile(rule['regex'], re.IGNORECASE if rule['policy']['ignore_case'] else 0)
    affected = [item for item in labelled if pattern.search(item[1])]
    if not affected:
        return []
    before_engine, after_engine = RuleEngine(rules), RuleEngine(with_rule(rules, rule))
    failures = []
    for source_id, text, labels in affected:
        before, _ = before_engine.apply(text)
        after, _ = after_engine.apply(text)
        for field, want in labels.items():
            old, new = _state(before.get(field), want), _state(after.get(field), want)
            if (old == 'ok' and new != 'ok') or (old == 'missing' and new == 'wrong'):
                failures.append(source_id)
                break
    return failures


def learn_raw_file(input_path: str | Path, root: str | Path, *,
                   proposer: Any | None = None, provider: str = 'openai',
                   model: str | None = None,
                   llm_timeout: float = 120, max_records: int | None = None,
                   llm_limit: int | None = None, bootstrap: int = 0,
                   log_path: str | Path | None = None,
                   output_path: str | Path | None = None,
                   sync_output_only: bool = False) -> dict[str, Any]:
    """Learn, extract and checkpoint each record before moving to the next one.

    bootstrap: the first this many LLM records are extracted entirely by the LLM. Their
        output takes the LLM's values, and any rule that gives a value the LLM disagrees
        with is disabled.
    llm_limit: at most this many records are sent to the LLM over all runs of this input
        (bootstrap records included); after that the rest is extracted with the modules
        alone. None means no limit.
    max_records: at most this many LLM-reviewed records in this run.
    """
    root, input_path = Path(root), Path(input_path)
    if max_records is not None and max_records < 1:
        raise ValueError('max_records must be positive')
    if llm_limit is not None and llm_limit < 0:
        raise ValueError('llm_limit must be >= 0')
    if bootstrap < 0:
        raise ValueError('bootstrap must be >= 0')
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

    def read_completed(path: Path) -> dict[int, dict[str, Any]]:
        rows: dict[int, dict[str, Any]] = {}
        if not path.exists():
            return rows
        for line in path.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get('input_sha256') != input_hash or row.get('model') != model_name:
                raise LogMismatchError(f'Learning log does not match current raw input and model: {path}')
            rows[row['index']] = row
        return rows

    try:
        log_rows = read_completed(log)
    except LogMismatchError:
        if log_path is not None:
            raise ValueError(f'--log belongs to another input or model; choose a new log path: {log}') from None
        model_hash = hashlib.sha256(str(model_name).encode('utf-8')).hexdigest()[:8]
        log = log.with_name(f'{input_path.stem}.{provider}.{input_hash[:12]}.{model_hash}.raw_rules.jsonl')
        log_rows = read_completed(log)
    completed = set(log_rows)
    # Records already sent to the LLM; rows from logs before 'mode' existed were all LLM calls.
    llm_used = sum(row.get('mode', 'llm') in {'llm', 'bootstrap'} for row in log_rows.values())
    bootstrap_used = sum(row.get('mode') == 'bootstrap' for row in log_rows.values())
    # Every record the LLM has labelled; new rules must not make any of them worse.
    labelled = [(records[index]['id'], records[index]['text'], row['labels'])
                for index, row in sorted(log_rows.items())
                if isinstance(row.get('labels'), dict) and 0 <= index < len(records)]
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

    def extract_record(record: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any]:
        structured, evidence, warnings = apply_rules(record['text'], rules)
        errors = output_validator.validate(record['text'], structured, evidence)
        if errors:
            structured, evidence = {}, []
        return {'id': record['id'], 'source': record['source'], 'raw_text': record['text'],
                'annotated_text': annotate(record['text'], evidence),
                'structured': structured, 'evidence': evidence, 'validation': {'errors': errors, 'warnings': warnings},
                'candidate_ids': [], 'status': 'extracted' if structured else 'unresolved'}

    def append_row(stream: Any, row: dict[str, Any], durable: bool = True) -> None:
        stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        stream.flush()
        if durable:
            os.fsync(stream.fileno())

    def log_row(index: int, record: dict[str, Any], mode: str, **extra: Any) -> dict[str, Any]:
        return {'input_sha256': input_hash, 'index': index, 'source_id': record['id'],
                'model': model_name, 'mode': mode, **extra}

    def disable_wrong_rules(record: dict[str, Any], labels: dict[str, Any]) -> list[str]:
        """Disable every rule whose value on this record differs from the LLM's label."""
        nonlocal current_rules
        disabled: list[str] = []
        while True:
            _, found = RuleEngine(current_rules).apply(record['text'])
            wrong = [item for item in found if item['field'] in labels
                     and _state(item['value'], labels[item['field']]) != 'ok'
                     and item['rule_id'] not in disabled]
            if not wrong:
                return disabled
            for item in wrong:
                reason = (f"bootstrap record {record['id']}: rule gave {item['value']!r} "
                          f"from {item['text']!r}, LLM label {labels[item['field']]!r}")
                memory.disable(item['field'], item['rule_id'], reason)
                disabled.append(item['rule_id'])
            current_rules = memory.list()

    def take_llm_values(row: dict[str, Any], labels: dict[str, Any], raw: dict[str, str]) -> dict[str, Any]:
        """Bootstrap output: the LLM's value wherever the modules differ from it."""
        text = row['raw_text']
        structured, evidence, taken = dict(row['structured']), list(row['evidence']), []
        for field, want in labels.items():
            if _state(structured.get(field), want) == 'ok':
                continue
            structured.pop(field, None)
            evidence = [item for item in evidence if item['field'] != field]
            if want is None:
                continue
            value_text = raw[field].strip()
            start = text.casefold().find(value_text.casefold())
            structured[field] = want
            taken.append(field)
            if start >= 0 and text[start:start + len(value_text)].casefold() == value_text.casefold():
                evidence.append({'field': field, 'value': want, 'rule_id': 'llm',
                                 'text': text[start:start + len(value_text)],
                                 'start': start, 'end': start + len(value_text)})
        evidence.sort(key=lambda item: item['start'])
        return {**row, 'structured': structured, 'evidence': evidence, 'llm_fields': taken,
                'annotated_text': annotate(text, evidence),
                'status': 'extracted' if structured else 'unresolved'}

    reviewed = learned = rejected = 0
    recovered = no_missing = module_only = bootstrapped = disabled_count = 0
    error = None
    current_rules = memory.list()
    with log.open('a', encoding='utf-8') as stream, output.open('a', encoding='utf-8') as output_stream:
        # Older learn runs wrote only a progress log. Rebuild their missing output
        # with the currently saved modules, without spending another LLM call.
        for index in sorted(completed - output_indexes):
            row, logged = extract_record(records[index], current_rules), log_rows.get(index, {})
            if logged.get('mode') == 'bootstrap':
                row = take_llm_values(row, logged['labels'], logged.get('raw_labels', {}))
            append_row(output_stream, row)
            output_indexes.add(index)
            recovered += 1
        if sync_output_only:
            return {'records': len(records), 'reviewed_records': 0, 'learned_rules': 0,
                    'rejected_proposals': 0, 'completed_records': len(completed),
                    'bootstrap_records': 0, 'disabled_rules': 0,
                    'no_missing_records': 0, 'module_only_records': 0, 'labelled_records': len(labelled),
                    'output_records': len(output_indexes), 'recovered_output_records': recovered,
                    'output': str(output), 'log': str(log),
                    'rule_modules': str(memory.directory), 'llm_error': None}
        for index, record in enumerate(records):
            if index in completed:
                continue
            if llm_limit is not None and llm_used >= llm_limit:
                # Past the LLM limit the modules are final: extract only.
                append_row(stream, log_row(index, record, 'module'), durable=False)
                completed.add(index)
                append_row(output_stream, extract_record(record, current_rules), durable=False)
                output_indexes.add(index)
                module_only += 1
                continue
            if max_records is not None and reviewed >= max_records:
                break
            is_bootstrap = bootstrap_used < bootstrap
            rules_before = current_rules
            structured, evidence, _ = apply_rules(record['text'], rules_before)
            missing = [field for field in learnable if field not in structured]
            if not missing and not is_bootstrap:
                append_row(stream, log_row(index, record, 'no_missing'))
                completed.add(index)
                append_row(output_stream, extract_record(record, current_rules))
                output_indexes.add(index)
                no_missing += 1
                continue
            # Read the actual JSON files so the LLM sees the source of extraction rules.
            modules = [json.loads(path.read_text(encoding='utf-8'))
                       for path in sorted(memory.directory.glob('*.json'))
                       if path.stem.startswith('_') or path.stem in learnable]
            try:
                # Bootstrap: the LLM sees no module output and labels every learnable field.
                response = (reviewer.propose(record, modules, learnable, {}, []) if is_bootstrap
                            else reviewer.propose(record, modules, learnable, structured, evidence))
                if not isinstance(response, dict) or not isinstance(response.get('rules'), list):
                    raise ValueError('LLM response must contain a rules array')
            except Exception as exc:
                error = f"record {index} ({record['id']}): {type(exc).__name__}: {exc}"
                break
            reviewed += 1
            llm_used += 1
            # Labels of this record: the LLM's answer for the fields it was asked about,
            # plus (outside bootstrap) what the modules found for the rest.
            labels = {} if is_bootstrap else {field: value for field, value in structured.items()
                                              if field in learnable}
            raw_answers: dict[str, str] = {}
            answered = response.get('labels') if isinstance(response.get('labels'), dict) else {}
            for field in (learnable if is_bootstrap else missing):
                if field in answered:
                    value = label_value(memory, fields, field, answered[field], record['text'])
                    if value is not UNKNOWN:
                        labels[field] = value
                        if value is not None:
                            raw_answers[field] = answered[field]
            labelled.append((record['id'], record['text'], labels))
            disabled: list[str] = []
            if is_bootstrap:
                bootstrap_used += 1
                bootstrapped += 1
                disabled = disable_wrong_rules(record, labels)
                disabled_count += len(disabled)
                rules_before = current_rules
                structured, evidence, _ = apply_rules(record['text'], rules_before)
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
                effective = {**rule, 'policy': memory.policy_for(field)}
                config = memory.normalizer_config(field, checked['normalizer'])
                if config is not None:
                    effective['normalizer_config'] = config
                broken = regression_failures(effective, rules_before, labelled)
                if broken:
                    rejected_in_record.append(f'{field}: regression on {len(broken)} labelled record(s) '
                                              f'({", ".join(broken[:3])})')
                    continue
                try:
                    saved = memory.add(rule, [], [record['id']])
                except ValueError as exc:
                    rejected_in_record.append(f'{field}: {exc}')
                    continue
                accepted.append(saved)
                # A subsequent proposal in this same response sees the new rule's evidence.
                rules_before = current_rules = memory.list()
                structured, evidence, _ = apply_rules(record['text'], rules_before)
            learned += len(accepted)
            rejected += len(rejected_in_record)
            # Log first: if output writing fails, a resume can reconstruct it
            # without repeating the LLM request or duplicating learned rules.
            append_row(stream, log_row(index, record, 'bootstrap' if is_bootstrap else 'llm',
                                       usage=getattr(reviewer, 'last_usage', {}),
                                       missing=missing, labels=labels, raw_labels=raw_answers,
                                       proposed=len(response['rules']),
                                       learned_rule_ids=[rule['id'] for rule in accepted],
                                       disabled_rule_ids=disabled,
                                       rejected=rejected_in_record))
            completed.add(index)
            row = extract_record(record, current_rules)
            if is_bootstrap:
                row = take_llm_values(row, labels, raw_answers)
            append_row(output_stream, row)
            output_indexes.add(index)
    return {'records': len(records), 'reviewed_records': reviewed, 'learned_rules': learned,
            'rejected_proposals': rejected, 'completed_records': len(completed),
            'bootstrap_records': bootstrapped, 'disabled_rules': disabled_count,
            'no_missing_records': no_missing, 'module_only_records': module_only,
            'labelled_records': len(labelled),
            'output_records': len(output_indexes), 'recovered_output_records': recovered,
            'output': str(output), 'log': str(log),
            'rule_modules': str(memory.directory), 'llm_error': error}
