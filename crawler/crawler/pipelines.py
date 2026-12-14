from pymongo import MongoClient


class MongoPipeline:

    def open_spider(self, spider):

        self.client = MongoClient(
            "mongodb://127.0.0.1:27017"
        )

        self.db = self.client["RealEasteDB"]
        self.collection = self.db["text2"]

        self.collection.create_index(
            "url",
            unique=True
        )

    def close_spider(self, spider):

        self.client.close()

    def process_item(self, item, spider):

        self.collection.update_one(
            {"url": item["url"]},
            {
                "$set": {
                    "text": item["text"]
                }
            },
            upsert=True
        )

        return item