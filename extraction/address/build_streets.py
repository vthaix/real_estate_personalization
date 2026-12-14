"""Build data/admin/streets.json from crawled listings; no network and no external street data."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from real_estate_personalization.extraction.address.gazetteer import DATA
from real_estate_personalization.extraction.address.resolver import AddressResolver
from real_estate_personalization.extraction.address.street import MIN_LEXICON, build_lexicon
from real_estate_personalization.extraction.pipeline.run import load_records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', action='append', required=True, help='Raw JSON/JSONL; repeat for more batches')
    parser.add_argument('--output', type=Path, default=DATA / 'streets.json')
    args = parser.parse_args()
    resolver = AddressResolver()
    texts = {record['text'] for path in args.input for record in load_records(path)}
    streets = build_lexicon((text, resolver.resolve(text)[0]) for text in sorted(texts))
    data = {'inputs': [Path(path).name for path in args.input], 'min_listings': MIN_LEXICON, 'streets': streets}
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'{args.output}: {sum(map(len, streets.values()))} streets in {len(streets)} provinces')


if __name__ == '__main__':
    main()
