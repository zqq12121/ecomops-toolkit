"""Scrapy 爬虫：
- search_html  解析服务端渲染的搜索页（parsel + 配置化选择器）
- search_api   直接调用搜索接口（抓包发现，带 token，首页拿到总页数后并发拉取其余页）
- home_ads     首页广告位
- books        公开练习站 books.toscrape.com 适配器（BeautifulSoup 解析），证明对真实站点可用
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any
from urllib.parse import quote

import scrapy
from bs4 import BeautifulSoup
from scrapy.http import Response

from ecomops.config import get_settings
from ecomops.extract import parse_api_json, parse_list_parsel
from ecomops.monitor import SEARCH_REQUIRED
from ecomops.parsing import normalize_ad_item, normalize_search_item, parse_price

DEFAULT_KEYWORDS: list[str] = ["手机", "耳机", "键盘", "显示器"]


class BaseSpider(scrapy.Spider):
    source = "mock"
    required_fields: tuple[str, ...] = SEARCH_REQUIRED

    def __init__(self, keywords: str | list[str] = "", max_pages: int | str = 3, base_url: str = "",
                 *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        kws = keywords.split(",") if isinstance(keywords, str) else keywords
        self.keywords = [k.strip() for k in kws if k.strip()] or DEFAULT_KEYWORDS
        self.max_pages = int(max_pages)
        self.base_url = (base_url or get_settings().base_url).rstrip("/")


class SearchHtmlSpider(BaseSpider):
    name = "search_html"

    async def start(self) -> AsyncIterator[scrapy.Request]:
        for kw in self.keywords:
            yield scrapy.Request(f"{self.base_url}/search?q={quote(kw)}&page=1", cb_kwargs={"keyword": kw, "page": 1})

    def parse(self, response: Response, keyword: str, page: int) -> Iterator[Any]:
        records, next_url = parse_list_parsel(response.text, "search_page")
        for r in records:
            yield normalize_search_item(r, keyword=keyword, page=page, source=self.source)
        if next_url and page < self.max_pages:
            yield response.follow(next_url, callback=self.parse, cb_kwargs={"keyword": keyword, "page": page + 1})


class SearchApiSpider(BaseSpider):
    name = "search_api"
    token: str = ""

    async def start(self) -> AsyncIterator[scrapy.Request]:
        yield self._token_request([(kw, 1) for kw in self.keywords])

    def _token_request(self, pending: list[tuple[str, int]]) -> scrapy.Request:
        return scrapy.Request(f"{self.base_url}/api/token", callback=self.on_token, dont_filter=True,
                              cb_kwargs={"pending": pending}, priority=10)

    def _api_request(self, keyword: str, page: int) -> scrapy.Request:
        return scrapy.Request(
            f"{self.base_url}/api/search?q={quote(keyword)}&page={page}",
            headers={"X-Token": self.token, "Accept": "application/json"},
            callback=self.parse_api, cb_kwargs={"keyword": keyword, "page": page},
            meta={"handle_httpstatus_list": [401]}, dont_filter=True,
        )

    def on_token(self, response: Response, pending: list[tuple[str, int]]) -> Iterator[scrapy.Request]:
        self.token = response.json()["token"]
        for kw, page in pending:
            yield self._api_request(kw, page)

    def parse_api(self, response: Response, keyword: str, page: int) -> Iterator[Any]:
        if response.status == 401:  # token 过期：刷新后重放
            self.crawler.stats.inc_value("ecomops/token_refresh")
            yield self._token_request([(keyword, page)])
            return
        records, total_pages = parse_api_json(response.json())
        for r in records:
            yield normalize_search_item(r, keyword=keyword, page=page, source=self.source)
        if page == 1:  # 已知总页数，其余页一次性并发发出
            for p in range(2, min(total_pages, self.max_pages) + 1):
                yield self._api_request(keyword, p)


class HomeAdsSpider(BaseSpider):
    name = "home_ads"
    required_fields = ("product_id", "title", "price", "slot_name", "position")

    async def start(self) -> AsyncIterator[scrapy.Request]:
        yield scrapy.Request(f"{self.base_url}/")

    def parse(self, response: Response) -> Iterator[dict[str, Any]]:
        records, _ = parse_list_parsel(response.text, "home_ads")
        for r in records:
            yield normalize_ad_item(r, source=self.source)


class BooksToScrapeSpider(BaseSpider):
    """books.toscrape.com 是专供爬虫练习的公开站点；这里限速 1 req/s，礼貌采集。"""
    name = "books"
    source = "books_toscrape"
    required_fields = ("product_id", "title", "price", "rank")
    custom_settings = {"DOWNLOAD_DELAY": 1.0, "CONCURRENT_REQUESTS_PER_DOMAIN": 1}
    start_url = "https://books.toscrape.com/catalogue/page-1.html"

    async def start(self) -> AsyncIterator[scrapy.Request]:
        yield scrapy.Request(self.start_url, cb_kwargs={"page": 1})

    def parse(self, response: Response, page: int) -> Iterator[Any]:
        soup = BeautifulSoup(response.text, "lxml")
        for i, art in enumerate(soup.select("article.product_pod"), start=1):
            a = art.select_one("h3 a")
            price = art.select_one(".price_color")
            if a is None:
                continue
            slug = str(a["href"]).rstrip("/").split("/")[-2] if "/" in str(a["href"]) else str(a["href"])
            yield {
                "item_type": "search", "source": self.source, "keyword": "books.toscrape", "page": page,
                "product_id": f"BK-{slug}"[:64], "title": a.get("title") or a.get_text(strip=True),
                "price": parse_price(price.get_text() if price else None), "original_price": None,
                "shop": "books.toscrape.com", "sales": None, "rank": (page - 1) * 20 + i, "is_ad": False,
                "_fallbacks": [],
            }
        nxt = soup.select_one("li.next a")
        if nxt and page < self.max_pages:
            yield response.follow(str(nxt["href"]), callback=self.parse, cb_kwargs={"page": page + 1})


SPIDERS: dict[str, type[BaseSpider]] = {
    cls.name: cls for cls in (SearchHtmlSpider, SearchApiSpider, HomeAdsSpider, BooksToScrapeSpider)
}
