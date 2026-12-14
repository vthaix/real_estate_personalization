"""Separate extraction and candidate learning commands."""
from __future__ import annotations

import argparse
import json
from collections import Counter
import sys
from pathlib import Path

from real_estate_personalization.extraction.agents.address_labeler import AddressLabeler
from real_estate_personalization.extraction.pipeline.candidate import load_candidates
from real_estate_personalization.extraction.pipeline.evaluate import as_markdown, read_samples, score
from real_estate_personalization.extraction.pipeline.labeling import label_samples, write_sample
from real_estate_personalization.extraction.pipeline.learn import learn_queue, promote_queue, rescore_queue
from real_estate_personalization.extraction.pipeline.learn_raw import learn_raw_file
from real_estate_personalization.extraction.pipeline.run import extract_file
from real_estate_personalization.extraction.pipeline.steps import FAILED, REJECTED, SKIPPED, STEPS, Pipeline, StepError, StepRejected, StepSkipped

ROOT = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> None:
    arguments = list(sys.argv[1:] if argv is None else argv)
    # Keep the original `main.py --input ...` invocation as extraction only.
    if not arguments or arguments[0] not in {'step', 'status-run', 'evaluate', 'sample', 'label', 'extract', 'learn', 'review', 'promote', 'status', 'migrate-candidates'}:
        arguments.insert(0, 'extract')
    parser = argparse.ArgumentParser(description='Rule extraction and separate candidate learning')
    commands = parser.add_subparsers(dest='command', required=True)
    step = commands.add_parser('step', help='Run one pipeline step; the last output line is JSON')
    step.add_argument('name', choices=STEPS)
    step.add_argument('--run-id', default='manual', help='Groups the steps of one run, e.g. the Airflow run id')
    step.add_argument('--force', action='store_true', help='extract: include unchanged batches')
    step.add_argument('--skip-tests', action='store_true', help='extract: allow changed code without the test step')
    step.add_argument('--accept', action='store_true', help='check: pass although a quality gate failed')
    step.add_argument('--config', default=str(ROOT / 'pipeline_config.json'))
    run_status = commands.add_parser('status-run', help='Show the completed steps of a run')
    run_status.add_argument('--run-id', default='manual')
    commands.add_parser('evaluate', help='Score published outputs on the labelled samples')
    sample = commands.add_parser('sample', help='Draw a new stratified sample to label')
    sample.add_argument('--batch', required=True, help='Batch name without .json, e.g. data_01')
    sample.add_argument('--size', type=int, default=200)
    label = commands.add_parser('label', help='Fill unlabelled sample rows with an LLM')
    label.add_argument('--provider', choices=['ollama', 'copilot'], required=True,
                       help='ollama runs locally; copilot sends listing text to GitHub Copilot')
    label.add_argument('--model')
    label.add_argument('--limit', type=int)
    label.add_argument('--llm-timeout', type=float, default=120)
    extract = commands.add_parser('extract', help='Read raw JSON and create structured output/candidates')
    extract.add_argument('--input', required=True, help='Raw JSON or JSONL file')
    extract.add_argument('--output', help='Structured JSON output path')
    learn = commands.add_parser('learn', help='Read raw JSON sequentially and learn JSON rules immediately')
    learn.add_argument('--input', required=True, help='Raw JSON or JSONL file')
    learn.add_argument('--provider', choices=['openai', 'copilot'], default='openai',
                       help='LLM provider for raw rule learning')
    learn.add_argument('--model', help='Model ID; defaults to gpt-6-sol for OpenAI or Copilot CLI selection')
    learn.add_argument('--llm-limit', type=int,
                       help='Send at most N records to the LLM (counted over all runs of this input); '
                            'the rest use the modules alone. Default: no limit')
    learn.add_argument('--bootstrap', type=int, default=0,
                       help='The first N LLM records are extracted entirely by the LLM; rules that '
                            'disagree with it are disabled. Default: 0')
    learn.add_argument('--max-records', type=int, help='Send at most this many new records to the LLM in this run')
    learn.add_argument('--log', help='Progress JSONL path for resuming the same input')
    learn.add_argument('--output', help='Incremental structured JSONL output path')
    learn.add_argument('--sync-output-only', action='store_true',
                       help='Rebuild missing output from completed learning log; do not call LLM')
    learn.add_argument('--llm-timeout', type=float, default=120, help='Seconds to wait for each LLM answer')
    review = commands.add_parser('review', help='Score candidates with the LLM; save decisions without adding rules')
    review.add_argument('--candidates', help='Candidate JSONL path')
    review.add_argument('--model', default='qwen3:4b', help='Local Ollama model')
    review.add_argument('--max-reviews', type=int, help='Review at most this many new candidates')
    review.add_argument('--llm-timeout', type=float, default=120, help='Seconds per Ollama answer')
    review.add_argument('--retry-needs-review', action='store_true',
                        help='Reconsider previously invalid LLM decisions')
    promote = commands.add_parser('promote', help='Add eligible saved proposals to JSON rule modules; no LLM')
    promote.add_argument('--candidates', help='Candidate JSONL path')
    promote.add_argument('--min-sources', type=int, default=2)
    promote.add_argument('--min-confidence', type=float, default=0.90)
    status = commands.add_parser('status', help='Show candidate decisions and confidence')
    status.add_argument('--candidates', help='Candidate JSONL path')
    status.add_argument('--limit', type=int, default=10, help='Show this many reviewed candidates')
    migration = commands.add_parser('migrate-candidates', help='Recompute evidence conf and migrate old decisions; no LLM')
    migration.add_argument('--candidates', help='Candidate JSONL path')
    args = parser.parse_args(arguments)
    if args.command == 'step':
        options = {'extract': {'force': args.force, 'skip_tests': args.skip_tests}, 'check': {'accept': args.accept}}
        given = [flag for flag, owner in (('force', 'extract'), ('skip_tests', 'extract'), ('accept', 'check'))
                 if getattr(args, flag) and owner != args.name]
        if given:
            parser.error(f"--{given[0].replace('_', '-')} does not apply to step {args.name}")
        code, result = 0, {'step': args.name, 'run_id': args.run_id}
        try:
            pipeline = Pipeline(ROOT, json.loads(Path(args.config).read_text(encoding='utf-8')), args.run_id)
            result = pipeline.step(args.name, **options.get(args.name, {}))
        except StepSkipped as exc:
            code, result = SKIPPED, {**result, 'skipped': str(exc)}
        except StepRejected as exc:
            code, result = REJECTED, {**result, 'rejected': str(exc)}
        except StepError as exc:
            code, result = FAILED, {**result, 'error': str(exc)}
        print(json.dumps(result, ensure_ascii=False))
        if code:
            raise SystemExit(code)
        return
    if args.command == 'status-run':
        pipeline = Pipeline(ROOT, {}, args.run_id)
        status = pipeline.status()
        print(f"Run {status['run_id']}; published run: {status['published'] or '-'}")
        for name, item in status['steps'].items():
            print(f"  {name:<8} " + (f"done {item['finished']} ({item['seconds']}s)" if item else '-'))
        return
    if args.command in {'evaluate', 'sample', 'label'}:
        outputs = {path.name.removesuffix('.structured.json'): json.loads(path.read_text(encoding='utf-8'))['records']
                   for path in sorted((ROOT / 'data/output').glob('*.structured.json'))}
        directory = ROOT / 'data/labeled'
        if args.command == 'evaluate':
            print(as_markdown(score(read_samples(directory), {
                row['id']: row['structured'] for rows in outputs.values() for row in rows})))
        elif args.command == 'sample':
            if args.batch not in outputs or args.size < 1:
                parser.error(f"batch must be one of {', '.join(outputs)} and size >= 1")
            print(write_sample(outputs[args.batch], args.batch, directory, args.size) or
                  'No sample written: the sheet exists or every listing is already sampled')
        else:
            result = label_samples(directory, {row['id']: row['raw_text'] for rows in outputs.values() for row in rows},
                                   AddressLabeler(args.provider, args.model, args.llm_timeout), args.limit)
            print(f"Labelled: {result['labelled']}" + (f"; stopped: {result['error']}" if result['error'] else ''))
        return
    if args.command == 'extract':
        summary = extract_file(args.input, ROOT, args.output)
        print(f"Records: {summary['records']}; extracted: {summary['extracted']}; "
              f"pending candidates: {summary['pending_candidates']}")
        print(f"Output: {summary['output']}")
        print(f"Candidates: {summary['candidates']}")
        return
    if args.command == 'learn':
        if ((args.max_records is not None and args.max_records < 1) or args.llm_timeout <= 0
                or (args.llm_limit is not None and args.llm_limit < 0) or args.bootstrap < 0):
            parser.error('max-records must be >= 1, llm-limit and bootstrap >= 0, llm-timeout > 0')
        summary = learn_raw_file(args.input, ROOT, provider=args.provider, model=args.model,
                                 max_records=args.max_records, llm_limit=args.llm_limit,
                                 bootstrap=args.bootstrap,
                                 llm_timeout=args.llm_timeout,
                                 log_path=args.log, output_path=args.output,
                                 sync_output_only=args.sync_output_only)
        print(f"Raw records: {summary['records']}; sent to LLM this run: {summary['reviewed_records']}; "
              f"learned rules: {summary['learned_rules']}; rejected proposals: {summary['rejected_proposals']}")
        print(f"Bootstrap records: {summary['bootstrap_records']}; "
              f"rules disabled: {summary['disabled_rules']}")
        print(f"Nothing missing (no LLM): {summary['no_missing_records']}; "
              f"modules only (--llm-limit reached): {summary['module_only_records']}; "
              f"labelled records for regression: {summary['labelled_records']}")
        print(f"Rule modules: {summary['rule_modules']}")
        print(f"Progress log: {summary['log']}")
        print(f"Structured output: {summary['output']} ({summary['output_records']} records; "
              f"recovered this run: {summary['recovered_output_records']})")
        if summary['llm_error']:
            print(f"LLM stopped; current record remains retryable. First error: {summary['llm_error']}")
        return
    if args.command == 'status':
        if args.limit < 0:
            parser.error('limit must be >= 0')
        path = Path(args.candidates) if args.candidates else ROOT / 'data/candidates/candidates.jsonl'
        if not path.is_file():
            parser.error(f'Candidate queue missing: {path}')
        candidates = load_candidates(path)
        counts = Counter(item.get('status', 'unknown') for item in candidates)
        print(f"Candidates: {len(candidates)}; " + '; '.join(
            f'{name}: {counts[name]}' for name in sorted(counts)))
        waiting = sum(item.get('status') == 'pending' and bool(item.get('proposal')) for item in candidates)
        print(f'Accepted proposals waiting for rule: {waiting}')
        reviewed = [item for item in candidates if item.get('llm_decision') or item.get('proposal')
                    or item.get('status') in {'rejected', 'needs_review', 'promoted'}]
        for item in reviewed[-args.limit:] if args.limit else []:
            decision = item.get('llm_decision') or item.get('proposal') or {}
            confidence = item.get('conf', decision.get('confidence'))
            reason = item.get('reason') or item.get('last_error') or '-'
            if len(reason) > 140:
                reason = reason[:137] + '...'
            print(f"{item['candidate_id']} status={item['status']} "
                  f"decision={decision.get('decision', '-')} "
                  f"field={decision.get('field', '-')} "
                  f"conf={confidence if confidence is not None else '-'} "
                  f"sources={item.get('score_evidence', {}).get('independent_sources', '-')} "
                  f"reason={reason}")
        return
    if args.command == 'migrate-candidates':
        path = Path(args.candidates) if args.candidates else ROOT / 'data/candidates/candidates.jsonl'
        if not path.is_file():
            parser.error(f'Candidate queue missing: {path}')
        summary = rescore_queue(ROOT, path)
        print(f"Updated {summary['rows']} candidates; scored: "
              f"{summary['scored']}; file: {path}")
        return
    if args.command == 'promote':
        if args.min_sources < 2 or not 0 < args.min_confidence <= 1:
            parser.error('min-sources must be >= 2 and min-confidence in (0, 1]')
        summary = promote_queue(ROOT, args.candidates, args.min_sources, args.min_confidence)
        print(f"Learned rules: {summary['learned_rules']}; "
              f"accepted proposals waiting for rule: {summary['pending_proposals']}")
        print(f"Rule modules: {summary['rule_modules']}")
        return
    if args.command == 'review':
        if ((args.max_reviews is not None and args.max_reviews < 1) or args.llm_timeout <= 0):
            parser.error('max-reviews must be >= 1 and llm-timeout > 0')
        summary = learn_queue(ROOT, args.candidates, model=args.model,
                              max_reviews=args.max_reviews, llm_timeout=args.llm_timeout,
                              promote=False, retry_needs_review=args.retry_needs_review)
        print(f"Reviewed candidates: {summary['reviewed_candidates']}; "
              f"pending candidates: {summary['pending_candidates']}; learned rules: 0")
        print(f"Candidates: {summary['candidates']}")
        if summary['llm_errors']:
            print(f"LLM review stopped; pending candidates retained. First error: {summary['llm_errors'][0]}")
        return


if __name__ == '__main__':
    main()
