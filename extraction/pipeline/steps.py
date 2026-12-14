"""Independent pipeline steps, one per Airflow task.

Each step reads and writes files only, under data/runs/<run_id>/, so a step can be run, retried
or skipped alone, in a separate process. Nothing outside the run folder changes before `publish`,
except that `crawl` writes to MongoDB, `export` adds a batch and `sample` adds a labelling sheet.

    crawl -> export -> test -> streets -> extract -> check -> publish -> sample
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

from real_estate_personalization.extraction.address.resolver import AddressResolver
from real_estate_personalization.extraction.address.street import MIN_LEXICON, build_lexicon
from real_estate_personalization.extraction.pipeline.evaluate import as_markdown, read_samples, score
from real_estate_personalization.extraction.pipeline.labeling import write_sample
from real_estate_personalization.extraction.pipeline.run import extract_file, load_records

STEPS = ('crawl', 'export', 'test', 'streets', 'extract', 'check', 'publish', 'sample')
STRUCTURED_SOURCES = ('address_breadcrumb', 'address_old_line', 'address_title')
BATCH_PATTERNS = ('data_*.json', 'crawl_*.json', '[0-9][0-9][0-9][0-9]_*.json')
# Finished batch files written by the crawler itself (`scrapy crawl realestate`), e.g. 1412_2.json.
CRAWLER_BATCH = re.compile(r'^\d{4}_\d+\.json$')
FINGERPRINT = ('address/*.py', 'pipeline/extract.py', 'pipeline/run.py', 'pipeline/candidate*.py', 'rules/*.py',
               'rules/modules/*.json', 'schemas/*.json', 'memory/rule_memory.py', 'agents/validation_agent.py',
               'data/admin/gazetteer.json', 'data/admin/aliases.json', 'data/admin/conversion.json')
# Exit codes: 99 is the default skip code of Airflow's BashOperator.
OK, FAILED, REJECTED, SKIPPED = 0, 1, 2, 99


class StepError(RuntimeError):
    """The step failed; published data is unchanged."""


class StepSkipped(RuntimeError):
    """There is nothing to do."""


class StepRejected(RuntimeError):
    """A quality gate refused the run."""


class Pipeline:
    def __init__(self, root: Path, config: dict[str, Any], run_id: str = 'manual',
                 code_root: Path | None = None, log: Callable[[str], None] | None = None) -> None:
        safe = re.sub(r'[^A-Za-z0-9_.-]+', '-', run_id).strip('-.')
        if not safe or len(safe) > 120:
            raise StepError(f'Invalid run id: {run_id!r}')
        self.root, self.config, self.run_id = Path(root), config, safe
        self.code_root = code_root or self.root
        self.log = log or (lambda text: print(text, file=sys.stderr))
        self.data = self.root / 'data'
        self.run_dir = self.data / 'runs' / safe
        self.state_path = self.data / 'state' / 'published.json'
        self.streets_path = self.data / 'admin' / 'streets.json'

    def step(self, name: str, **options: Any) -> dict[str, Any]:
        """Run one step and record its result in the run folder."""
        if name not in STEPS:
            raise StepError(f'Unknown step: {name}')
        with self._lock():
            # Results of this step and of every later one are no longer valid.
            for later in STEPS[STEPS.index(name):]:
                self._marker(later).unlink(missing_ok=True)
            started = datetime.now()
            result = getattr(self, f'_{name}')(**options)
            result = {'step': name, 'run_id': self.run_id, **result,
                      'seconds': round((datetime.now() - started).total_seconds(), 1)}
            self._write_json(self._marker(name), {**result, 'finished': datetime.now().isoformat(timespec='seconds')})
            return result

    def status(self) -> dict[str, Any]:
        return {'run_id': self.run_id, 'published': self._read_json(self.state_path, {}).get('run_id'),
                'steps': {name: self._read_json(self._marker(name), None) for name in STEPS}}

    # ---- 1. crawl, 2. export ---------------------------------------------------------

    def _crawl(self) -> dict[str, Any]:
        crawl = self.config['crawl']
        directory = (self.root / crawl['directory']).resolve()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        log = self.run_dir / 'crawl.log'
        self.log(f'Crawling in {directory}; log: {log}')
        with log.open('w', encoding='utf-8') as stream:
            try:
                result = subprocess.run(crawl['command'], cwd=directory, stdout=stream, stderr=subprocess.STDOUT,
                                        timeout=crawl['timeout_minutes'] * 60, check=False)
            except FileNotFoundError as exc:
                raise StepError(f"Crawler command or directory missing: {crawl['command'][0]} in {directory}") from exc
            except subprocess.TimeoutExpired as exc:
                raise StepError(f"Crawl exceeded {crawl['timeout_minutes']} minutes; see {log}") from exc
        if result.returncode:
            raise StepError(f'Crawl exited with {result.returncode}; see {log}')
        return {'log': str(log)}

    def _export(self) -> dict[str, Any]:
        """Write listings that are new or changed since earlier batches. A retry finds nothing new."""
        mongo = self.config['mongo']
        command = [mongo['mongoexport'], '--quiet', '--uri', mongo['uri'], '--db', mongo['database'],
                   '--collection', mongo['collection']]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise StepError(f'mongoexport failed: {exc}') from exc
        if result.returncode:
            raise StepError(f'mongoexport failed: {result.stderr.strip()[:300]}')
        rows = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        known = {(item.get('url'), item.get('text')) for path in self.batches()
                 for item in self._read_json(path, []) if isinstance(item, dict)}
        fresh, seen = [], set()
        for row in rows:
            key = (row.get('url'), row.get('text'))
            if not isinstance(row.get('text'), str) or not row['text'].strip() or key in known or key in seen:
                continue
            seen.add(key)
            fresh.append(row)
        self.log(f'Exported {len(rows)} listings; {len(fresh)} new or changed.')
        name = None
        if fresh:
            name = f"crawl_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.json"
            self._write_json(self.data / 'batches' / name, fresh, indent=None)
        return {'listings': len(rows), 'new': len(fresh), 'batch': name}

    # ---- 3. test ---------------------------------------------------------------------

    def _test(self) -> dict[str, Any]:
        """Unit tests; `extract` refuses code that has not passed them in this run."""
        result = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=self.code_root,
                                capture_output=True, text=True, check=False,
                                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        tail = result.stderr.strip().splitlines()
        if result.returncode:
            raise StepError('Unit tests failed:\n' + '\n'.join(tail[-15:]))
        return {'code': self.fingerprint(), 'summary': next((line for line in tail if line.startswith('Ran ')), '')}

    # ---- 4. streets ------------------------------------------------------------------

    def _streets(self) -> dict[str, Any]:
        batches = self._require_batches()
        resolver = AddressResolver()
        texts = {record['text'] for path in batches for record in load_records(path)}
        streets = build_lexicon((text, resolver.resolve(text)[0]) for text in sorted(texts))
        self._write_json(self.run_dir / 'streets.json', {'inputs': [path.name for path in batches],
                                                         'min_listings': MIN_LEXICON, 'streets': streets}, indent=1)
        return {'streets': sum(map(len, streets.values())), 'texts': len(texts),
                'hash': self._json_hash(streets), 'inputs': self._input_hashes(batches), 'code': self.fingerprint()}

    # ---- 5. extract ------------------------------------------------------------------

    def _extract(self, force: bool = False, skip_tests: bool = False) -> dict[str, Any]:
        batches = self._require_batches()
        inputs, code = self._input_hashes(batches), self.fingerprint()
        streets = self._require('streets')
        if streets['inputs'] != inputs or streets['code'] != code:
            raise StepError('Batches or code changed since the streets step; run it again')
        state = self._read_json(self.state_path, {})
        if state.get('code') != code and not skip_tests and (self._read_json(self._marker('test'), {}).get('code') != code):
            raise StepError('Code or rules changed since the published run; run the test step first')
        changed = [path for path in batches if force or state.get('code') != code
                   or state.get('streets') != streets['hash'] or state.get('inputs', {}).get(path.name) != inputs[path.name]
                   or not self.output(path).exists()]
        if not changed:
            raise StepSkipped('Nothing changed since the published run')
        staging = self.run_dir / 'output'
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        candidates = self.run_dir / 'candidates.jsonl'
        current = self.data / 'candidates' / 'candidates.jsonl'
        candidates.unlink(missing_ok=True)
        if current.exists():
            shutil.copyfile(current, candidates)
        lexicon = self._read_json(self.run_dir / 'streets.json', {})['streets']
        counts = {}
        for path in changed:
            summary = extract_file(path, self.root, staging / self.output(path).name, candidates, lexicon)
            counts[path.name] = summary['records']
            self.log(f"Extracted {path.name}: {summary['records']} records.")
        return {'batches': counts, 'inputs': inputs, 'code': code, 'streets': streets['hash'],
                'based_on': state.get('run_id')}

    # ---- 6. check --------------------------------------------------------------------

    def _check(self, accept: bool = False) -> dict[str, Any]:
        extracted = self._require_current_extract()
        report: dict[str, Any] = {'run_id': self.run_id, 'batches': {}, 'failures': [], 'warnings': []}
        new: dict[str, dict] = {}
        published: dict[str, dict] = {}
        for path in self.batches():
            previous = self._read_json(self.output(path), {}).get('records', [])
            published.update({row['id']: row['structured'] for row in previous})
            rows = previous
            if path.name in extracted['batches']:
                rows = self._read_json(self._staged(path), {})['records']
                report['batches'][path.name] = self._check_batch(path, rows, previous, report)
            new.update({row['id']: row['structured'] for row in rows})
        samples = read_samples(self.data / 'labeled')
        report['evaluation'] = score(samples, new)
        # The published output is scored on the same labels, so adding labels is not a regression.
        before = score([row for row in samples if row['id'] in published], published)
        report['published_evaluation'] = before
        for field, item in before['fields'].items():
            old, now = item['weighted']['precision'], report['evaluation']['fields'][field]['weighted']['precision']
            if old is not None and now is not None and old - now > self.config['gates']['max_precision_drop']:
                report['failures'].append(f'Precision of {field} dropped from {old:.1%} to {now:.1%}')
        report['accepted'] = bool(report['failures']) and accept
        report['status'] = 'accepted' if report['accepted'] else 'rejected' if report['failures'] else 'passed'
        self._write_json(self.run_dir / 'report.json', report)
        self._write_markdown(report)
        for item in report['failures']:
            self.log(f'GATE: {item}')
        for item in report['warnings']:
            self.log(f'WARNING: {item}')
        if report['status'] == 'rejected':
            raise StepRejected(f"{len(report['failures'])} quality gate(s) failed; see {self.run_dir / 'report.md'}")
        return {'status': report['status'], 'failures': report['failures'], 'warnings': report['warnings'],
                'report': str(self.run_dir / 'report.md')}

    def _check_batch(self, path: Path, rows: list[dict], previous: list[dict], report: dict[str, Any]) -> dict[str, Any]:
        gates, failures = self.config['gates'], report['failures']
        expected, coverage, before = len(load_records(path)), self.coverage(rows), self.coverage(previous)
        if len(rows) != expected:
            failures.append(f'{path.name}: {len(rows)} records, expected {expected}')
        errors = sum(bool(row['validation']['errors']) for row in rows)
        if errors:
            failures.append(f'{path.name}: {errors} records with validation errors')
        if len(rows) >= gates['min_records_for_coverage']:
            for field, minimum in gates['min_coverage'].items():
                if coverage.get(field, 0) < minimum:
                    failures.append(f'{path.name}: {field} coverage {coverage.get(field, 0):.1%} is below {minimum:.0%}')
        for field, value in before.items():
            if value - coverage.get(field, 0) > gates['max_coverage_drop']:
                failures.append(f'{path.name}: {field} coverage dropped from {value:.1%} to {coverage.get(field, 0):.1%}')
        sites: dict[str, Counter] = {}
        for row in rows:
            site = urlparse(row['source'].get('url') or '').netloc.casefold().removeprefix('www.') or 'unknown'
            rule = next((item['rule_id'] for item in row['evidence'] if item['field'] == 'province'), 'none')
            sites.setdefault(site, Counter())[rule] += 1
        for site, counts in sites.items():
            total = sum(counts.values())
            other = 1 - sum(counts[name] for name in STRUCTURED_SOURCES) / total
            if total >= 20 and other > self.config['warnings']['max_unstructured_address_share']:
                report['warnings'].append(f'{path.name}: {other:.0%} of {site} has no site address line; layout may have changed')
        alerts = [item for row in rows for item in row['validation'].get('warnings', [])]
        return {'records': len(rows), 'coverage': coverage, 'previous_coverage': before,
                'address_sources': {site: dict(counts) for site, counts in sites.items()},
                'address_warnings': dict(Counter(item['type'] for item in alerts)),
                'unmatched_units': Counter(item['text'] for item in alerts
                                           if item['type'] == 'ADDRESS_UNMATCHED').most_common(20)}

    @staticmethod
    def coverage(rows: list[dict]) -> dict[str, float]:
        counts = Counter(field for row in rows for field in row['structured'])
        return {field: round(count / len(rows), 4) for field, count in sorted(counts.items())} if rows else {}

    # ---- 7. publish ------------------------------------------------------------------

    def _publish(self) -> dict[str, Any]:
        """Only a passed or accepted check may replace the published data. Safe to retry."""
        extracted = self._require_current_extract()
        check = self._require('check')
        (self.data / 'output').mkdir(parents=True, exist_ok=True)
        for name in extracted['batches']:
            self._copy(self._staged(Path(name)), self.output(Path(name)))
        candidates = self.run_dir / 'candidates.jsonl'
        if candidates.exists():
            self._copy(candidates, self.data / 'candidates' / 'candidates.jsonl')
        elif self._read_json(self.state_path, {}).get('run_id') != self.run_id:
            raise StepError('Staged candidates are missing; run extract again')
        self._copy(self.run_dir / 'streets.json', self.streets_path)
        self._copy(self.run_dir / 'report.md', self.data / 'reports' / f'{self.run_id}.md')
        self._copy(self.run_dir / 'report.md', self.data / 'reports' / 'latest.md')
        # Written last: until then a retry repeats the copies.
        self._write_json(self.state_path, {'run_id': self.run_id, 'published': datetime.now().isoformat(timespec='seconds'),
                                           'code': extracted['code'], 'streets': extracted['streets'],
                                           'inputs': extracted['inputs'], 'check': check['status']})
        (self.run_dir / 'candidates.jsonl').unlink(missing_ok=True)  # large; the published copy is the same
        return {'batches': sorted(extracted['batches']), 'report': str(self.data / 'reports' / 'latest.md')}

    # ---- 8. sample -------------------------------------------------------------------

    def _sample(self) -> dict[str, Any]:
        """One labelling sheet for every published crawl batch that has none yet."""
        directory = self.data / 'labeled'
        directory.mkdir(parents=True, exist_ok=True)
        size, written = self.config['sample_size'], []
        for path in self.batches():
            if (not (path.name.startswith('crawl_') or CRAWLER_BATCH.match(path.name))
                    or not self.output(path).exists()):
                continue
            if any(directory.glob(f'{path.stem}_sample_*.csv')):
                continue
            sheet = write_sample(self._read_json(self.output(path), {})['records'], path.stem, directory, size)
            if sheet:
                written.append(str(sheet))
        return {'sheets': written}

    # ---- helpers ---------------------------------------------------------------------

    def batches(self) -> list[Path]:
        # An unfinished crawl (*.part.json) is not a batch.
        return sorted({path for pattern in BATCH_PATTERNS for path in (self.data / 'batches').glob(pattern)
                       if not path.name.endswith('.part.json')
                       and (not path.name[0].isdigit() or CRAWLER_BATCH.match(path.name))})

    def output(self, batch: Path) -> Path:
        return self.data / 'output' / f'{batch.stem}.structured.json'

    def fingerprint(self) -> str:
        """Changes whenever code, rules, schemas or the administrative gazetteer change."""
        digest = hashlib.sha256()
        for pattern in FINGERPRINT:
            for path in sorted(self.code_root.glob(pattern)):
                digest.update(str(path.relative_to(self.code_root)).encode() + self._hash(path).encode())
        return digest.hexdigest()

    def _staged(self, batch: Path) -> Path:
        return self.run_dir / 'output' / self.output(batch).name

    def _marker(self, name: str) -> Path:
        return self.run_dir / f'{name}.step.json'

    def _require(self, name: str) -> dict[str, Any]:
        result = self._read_json(self._marker(name), None)
        if result is None:
            raise StepError(f"Run {self.run_id}: step '{name}' has not completed")
        return result

    def _require_current_extract(self) -> dict[str, Any]:
        """Refuse results built from other code, other batches or an older published run."""
        extracted = self._require('extract')
        published = self._read_json(self.state_path, {}).get('run_id')
        if published not in {extracted['based_on'], self.run_id}:
            raise StepError(f'Run {published} was published after this run was extracted; run streets and extract again')
        if extracted['code'] != self.fingerprint() or extracted['inputs'] != self._input_hashes(self.batches()):
            raise StepError('Code or batches changed since extract; run streets and extract again')
        return extracted

    def _require_batches(self) -> list[Path]:
        batches = self.batches()
        if not batches:
            raise StepError(f"No batch in {self.data / 'batches'}")
        return batches

    def _input_hashes(self, batches: list[Path]) -> dict[str, str]:
        return {path.name: self._hash(path) for path in batches}

    @contextmanager
    def _lock(self) -> Iterator[None]:
        path = self.data / 'state' / 'pipeline.lock'
        path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                try:
                    os.kill(int(path.read_text() or 0), 0)
                except (ValueError, ProcessLookupError):
                    path.unlink(missing_ok=True)  # left by a step that was killed
                    continue
                except PermissionError:
                    pass
                raise StepError(f'Another step is running ({path})') from None
        else:
            raise StepError(f'Cannot take lock {path}')
        try:
            with os.fdopen(descriptor, 'w') as stream:
                stream.write(str(os.getpid()))
            yield
        finally:
            path.unlink(missing_ok=True)

    def _write_markdown(self, report: dict[str, Any]) -> None:
        text = [f"# Pipeline {self.run_id}: {report['status']}", '']
        for title, key in (('Lỗi chặn xuất bản', 'failures'), ('Cảnh báo', 'warnings')):
            if report[key]:
                text += [f'## {title}', ''] + [f'- {item}' for item in report[key]] + ['']
        for name, item in report['batches'].items():
            text += [f"## {name} ({item['records']} tin)", '', '| Trường | Trước | Sau |', '|---|---:|---:|']
            for field in sorted(set(item['coverage']) | set(item['previous_coverage'])):
                before = item['previous_coverage'].get(field)
                text.append(f"| {field} | {'–' if before is None else f'{before:.1%}'} | {item['coverage'].get(field, 0):.1%} |")
            text += ['', f"Cảnh báo địa chỉ: {item['address_warnings'] or 'không có'}", '']
            if item['unmatched_units']:
                text += ['Tên chưa có trong danh mục (xem xét thêm vào `data/admin/aliases.json`): '
                         + ', '.join(f'{unit} ({count})' for unit, count in item['unmatched_units']), '']
        text += ['## Độ chính xác trên mẫu có nhãn', '', as_markdown(report['evaluation']), '']
        (self.run_dir / 'report.md').write_text('\n'.join(text), encoding='utf-8')

    @staticmethod
    def _copy(source: Path, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + '.tmp')
        shutil.copyfile(source, temporary)
        os.replace(temporary, target)

    @staticmethod
    def _hash(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    @staticmethod
    def _json_hash(value: Any) -> str:
        return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()

    @staticmethod
    def _read_json(path: Path, default: Any) -> Any:
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default

    @staticmethod
    def _write_json(path: Path, value: Any, indent: int | None = 2) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + '.tmp')
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=indent) + '\n', encoding='utf-8')
        os.replace(temporary, path)
