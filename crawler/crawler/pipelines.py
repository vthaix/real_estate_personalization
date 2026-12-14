"""Where crawled listings go: `scrapy crawl realestate -a store=mongo` writes to MongoDB;
without it (the default) they go to a batch file in extraction/data/batches.

Batch file name: <day><month>_<n>.json, n = the crawl number of that day, e.g. 1412_2.json.
While crawling, and if the crawl does not finish, the file is <day><month>_<n>.part.json.
"""
import json
import re
from datetime import datetime
from pathlib import Path

from pymongo import MongoClient
from scrapy import signals

BATCH_NAME = re.compile(r'^(\d{4})_(\d+)(?:\.part)?\.json$')


def store_of(spider) -> str:
    store = getattr(spider, 'store', 'file')
    if store not in {'file', 'mongo'}:
        raise ValueError(f'store must be "file" or "mongo", not {store!r}')
    return store


class MongoPipeline:

    def open_spider(self, spider):
        self.active = store_of(spider) == 'mongo'
        if not self.active:
            return
        settings = spider.settings
        self.client = MongoClient(settings.get('MONGO_URI'))
        self.db = self.client[settings.get('MONGO_DATABASE')]
        self.collection = self.db[settings.get('MONGO_COLLECTION')]
        self.collection.create_index("url", unique=True)

    def close_spider(self, spider):
        if self.active:
            self.client.close()

    def process_item(self, item, spider):
        if self.active:
            self.collection.update_one(
                {"url": item["url"]},
                {"$set": {"text": item["text"]}},
                upsert=True
            )
        return item


class BatchFilePipeline:

    @classmethod
    def from_crawler(cls, crawler):
        pipeline = cls()
        # spider_closed carries the reason ('finished', 'shutdown', ...); close_spider does not.
        crawler.signals.connect(pipeline.spider_closed, signal=signals.spider_closed)
        return pipeline

    def open_spider(self, spider):
        self.active = store_of(spider) == 'file'
        if not self.active:
            return
        directory = Path(spider.settings.get('BATCHES_DIR'))
        directory.mkdir(parents=True, exist_ok=True)
        day = datetime.now().strftime('%d%m')
        numbers = [int(match.group(2)) for path in directory.iterdir()
                   if (match := BATCH_NAME.match(path.name)) and match.group(1) == day]
        stem = f'{day}_{max(numbers, default=0) + 1}'
        self.final = directory / f'{stem}.json'
        self.part = directory / f'{stem}.part.json'
        # Listings already saved unchanged in a finished batch are not written again.
        self.known = set()
        for path in directory.glob('*.json'):
            if path.name.endswith('.part.json'):
                continue
            try:
                rows = json.loads(path.read_text(encoding='utf-8'))
            except ValueError:
                continue
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict):
                    self.known.add((row.get('url'), row.get('text')))
        self.count = 0
        self.stream = self.part.open('w', encoding='utf-8')
        self.stream.write('[')
        spider.logger.info('Saving listings to %s', self.part)

    def process_item(self, item, spider):
        if not self.active:
            return item
        key = (item['url'], item['text'])
        if key in self.known:
            return item
        self.known.add(key)
        self.stream.write((',' if self.count else '') + '\n'
                          + json.dumps({'url': item['url'], 'text': item['text']}, ensure_ascii=False))
        self.stream.flush()
        self.count += 1
        return item

    def spider_closed(self, spider, reason):
        if not getattr(self, 'active', False):
            return
        self.stream.write('\n]\n')
        self.stream.close()
        if reason == 'finished':
            self.part.replace(self.final)
            spider.logger.info('Saved %s listings to %s', self.count, self.final)
        else:
            spider.logger.warning('Crawl stopped (%s); %s listings kept in %s', reason, self.count, self.part)
