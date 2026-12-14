"""Run a no-cost research pilot; never contacts an LLM or changes live rules."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from real_estate_personalization.extraction.memory.rule_memory import RuleMemory
from real_estate_personalization.extraction.pipeline.run import load_records
from real_estate_personalization.extraction.pipeline.candidate_detector import CandidateDetector
from real_estate_personalization.extraction.research.grouping import group_candidates
from real_estate_personalization.extraction.research.splits import build_manifest, site_of
from real_estate_personalization.extraction.rules.rule_engine import RuleEngine

ROOT = Path(__file__).resolve().parents[1]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8') as stream:
        for item in rows:
            stream.write(json.dumps(item, ensure_ascii=False) + '\n')


def run_pilot(input_path: str | Path, output_dir: str | Path,
              policy_path: str | Path = ROOT / 'schemas' / 'candidate_policy.json',
              batch_preview_limit: int = 100) -> dict[str, Any]:
    input_path, output_dir = Path(input_path), Path(output_dir)
    fields = json.loads((ROOT / 'schemas' / 'fields.json').read_text(encoding='utf-8'))['fields']
    records = load_records(input_path)
    raw = json.loads(input_path.read_text(encoding='utf-8')) if input_path.suffix == '.json' else None
    if isinstance(raw, dict):
        raw = next((raw[key] for key in ('records', 'items', 'data') if isinstance(raw.get(key), list)), [raw])
    for index, record in enumerate(records):
        original = raw[index] if isinstance(raw, list) else {}
        url = str(original.get('url') or record['source'].get('url') or '')
        record['url'] = url
        record['site'] = site_of(url)
        record['dataset_version'] = input_path.name
    manifest = build_manifest(records)
    splits = {row['source_id']: row['split'] for row in manifest}
    detector = CandidateDetector(policy_path, fields)
    engine = RuleEngine(RuleMemory(ROOT / 'rules' / 'modules', fields).list())
    candidates = []
    for record in records:
        _, evidence = engine.apply(record['text'])
        candidates.extend(detector.find(record, evidence))
    groups = group_candidates(candidates, splits, detector)
    output_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(output_dir / 'split_manifest.jsonl', manifest)
    write_jsonl(output_dir / 'candidates.jsonl', candidates)
    write_jsonl(output_dir / 'groups.jsonl', groups)
    # This is an offline preview, not an OpenAI Batch API submission.
    previews = [{'custom_id': group['group_id'], 'model': 'gpt-6.1-sol',
                 'allowed_fields': group['allowed_fields'], 'examples': group['examples']}
                for group in groups[:batch_preview_limit]]
    write_jsonl(output_dir / 'sol_batch_preview.jsonl', previews)
    summary = {
        'input': str(input_path), 'policy_version': detector.policy['version'],
        'records': len(records), 'split_counts': dict(Counter(row['split'] for row in manifest)),
        'candidate_count': len(candidates), 'candidate_counts_by_split': dict(Counter(splits[item['source_id']] for item in candidates)),
        'candidates_per_record': round(len(candidates) / len(records), 3) if records else 0,
        'groups_on_train': len(groups), 'groups_with_multiple_sources': sum(item['source_count'] >= 2 for item in groups),
        'batch_preview_count': len(previews), 'llm_calls': 0, 'api_cost_usd': 0,
    }
    (output_dir / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description='Offline candidate and split research pilot')
    parser.add_argument('--input', default=str(ROOT / 'data' / 'batches' / 'data_01.json'))
    parser.add_argument('--output-dir', default=str(ROOT / 'data' / 'research' / 'pilot_01'))
    parser.add_argument('--batch-preview-limit', type=int, default=100)
    args = parser.parse_args()
    if args.batch_preview_limit < 0:
        parser.error('--batch-preview-limit must be >= 0')
    print(json.dumps(run_pilot(args.input, args.output_dir,
                               batch_preview_limit=args.batch_preview_limit), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
