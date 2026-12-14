import scrapy
from real_estate_personalization.crawler.crawler.items import RealestateItem


class RealestateSpider(scrapy.Spider):

    name = "realestate"
    websites = [

        {
            "name": "radanhadat",
            "domain": "radanhadat.vn",
            "base_url": "https://radanhadat.vn",

            "page": "https://radanhadat.vn/mua-ban-nha-dat-toan-quoc?page={page}",

            "listing_selector": ".listing-item-wrapper",
            "detail_selector": ".listing-detail-left",
            "exclude_selector": ""
        },

        {
            "name": "bds",
            "domain": "bds.com.vn",
            "base_url": "https://bds.com.vn",

            "page": "https://bds.com.vn/mua-ban-nha-dat-page{page}",

            "listing_selector": ".item-nhadat",
            "detail_selector": ".primary.fll",
            "exclude_selector": ".box-product-related"
        },
        
        {
            "name": "batdongsan",
            "domain": "batdongsan.com.vn",
            "base_url": "https://batdongsan.com.vn",

            "page": "https://batdongsan.com.vn/nha-dat-ban/p{page}",

            "listing_selector": ".js__card.js__card-full-web",
            "detail_selector": ".re__pr-info pr-info.js__product-detail-web",
            "exclude_selector": ".js__video-listings-ldp-lazyload-container.lazyloaded"
        }

    ]
    start_urls = []

    for website in websites:

        for page in range(1, 201):

            url = website["page"].format(page=page)

            start_urls.append(url)

    def parse(self, response):

        self.logger.info(
            "CATEGORY: %s",
            response.url
        )

        # Tìm config website
        website = self.get_website_config(response.url)

        if not website:

            self.logger.warning(
                "NO WEBSITE CONFIG: %s",
                response.url
            )

            return

        listing_selector = website["listing_selector"]

        listings = response.css(listing_selector)

        self.logger.info(
            "[%s] FOUND %s LISTINGS",
            website["name"],
            len(listings)
        )

        for listing in listings:

            href = listing.css("a::attr(href)").get()

            if not href:
                continue

            url = response.urljoin(href)

            if not url.startswith(("http://", "https://")):
                continue

            self.logger.info(
                "[%s] LISTING: %s",
                website["name"],
                url
            )

            yield scrapy.Request(
                url=url,
                callback=self.parse_detail,
                meta={
                    "website": website
                }
            )

    def parse_detail(self, response):

        website = response.meta["website"]

        self.logger.info(
            "[%s] DETAIL: %s",
            website["name"],
            response.url
        )

        detail_selector = website["detail_selector"]

        detail = response.css(detail_selector)

        if not detail:

            self.logger.warning(
                "[%s] DETAIL SELECTOR NOT FOUND: %s",
                website["name"],
                response.url
            )

            return
        
        exclude_selector = website["exclude_selector"]

        if exclude_selector:

            for element in detail.css(exclude_selector):

                element.drop()

        text = detail.css("::text").getall()

        text = " ".join(text)

        text = " ".join(text.split())

        item = RealestateItem()

        item["url"] = response.url
        item["text"] = text

        yield item

    def get_website_config(self, url):

        for website in self.websites:

            if website["domain"] in url:

                return website

        return None