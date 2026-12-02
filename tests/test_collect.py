"""采集相关：字段解析、配置化选择器（含改版兜底）、Scrapy 回调、靶场反爬行为。"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from scrapy.http import HtmlResponse, TextResponse

from ecomops.collect.spiders import SearchApiSpider, SearchHtmlSpider
from ecomops.extract import parse_api_json, parse_list_bs4, parse_list_parsel
from ecomops.parsing import parse_price, parse_sales
from tests.conftest import make_client


@pytest.mark.parametrize("text,expected", [("¥1,299.00", 1299.0), ("￥20,168.55", 20168.55), ("£51.77", 51.77),
                                           ("1844.6", 1844.6), ("", None), (None, None), (99, 99.0)])
def test_parse_price(text: object, expected: float | None) -> None:
    assert parse_price(text) == expected


@pytest.mark.parametrize("text,expected", [("月销 1.2万+", 12000), ("已售3000+", 3000), ("86", 86), ("", None)])
def test_parse_sales(text: str, expected: int | None) -> None:
    assert parse_sales(text) == expected


def test_parsel_and_bs4_agree_on_v1(client_v1: TestClient) -> None:
    html = client_v1.get("/search", params={"q": "耳机"}).text
    a, next_a = parse_list_parsel(html, "search_page")
    b, next_b = parse_list_bs4(html, "search_page")
    assert len(a) == 20 and a == b and next_a == next_b
    assert all(r["_fallbacks"] == [] for r in a)
    assert sum(r["is_ad"] for r in a) == 2


def test_v2_redesign_is_parsed_via_fallback(client_v1: TestClient, client_v2: TestClient) -> None:
    """页面改版后：数据仍然完整，且每条记录都标记了命中备用选择器（触发告警）。"""
    v1, _ = parse_list_parsel(client_v1.get("/search", params={"q": "耳机"}).text, "search_page")
    v2, next_url = parse_list_parsel(client_v2.get("/search", params={"q": "耳机"}).text, "search_page")
    strip = lambda rows: [(r["product_id"], parse_price(r["price"]), r["is_ad"]) for r in rows]  # noqa: E731
    assert strip(v1) == strip(v2)
    assert next_url and "page=2" in next_url
    assert all("price" in r["_fallbacks"] and "item" in r["_fallbacks"] for r in v2)


def test_api_json_both_versions(client_v1: TestClient, client_v2: TestClient) -> None:
    out = []
    for c in (client_v1, client_v2):
        token = c.get("/api/token").json()["token"]
        records, total = parse_api_json(c.get("/api/search", params={"q": "耳机"}, headers={"X-Token": token}).json())
        out.append(([r["product_id"] for r in records], total))
    assert out[0] == out[1] and out[0][1] > 1


def test_html_spider_parse_yields_items_and_next_page(client_v1: TestClient) -> None:
    html = client_v1.get("/search", params={"q": "耳机", "page": 1}).text
    spider = SearchHtmlSpider(keywords="耳机", max_pages=3, base_url="http://test")
    resp = HtmlResponse(url="http://test/search?q=耳机&page=1", body=html, encoding="utf-8")
    out = list(spider.parse(resp, keyword="耳机", page=1))
    items = [o for o in out if isinstance(o, dict)]
    requests = [o for o in out if not isinstance(o, dict)]
    assert len(items) == 20 and items[0]["rank"] == 1 and isinstance(items[0]["price"], float)
    assert len(requests) == 1 and "page=2" in requests[0].url


def test_html_spider_respects_max_pages(client_v1: TestClient) -> None:
    html = client_v1.get("/search", params={"q": "耳机", "page": 1}).text
    spider = SearchHtmlSpider(keywords="耳机", max_pages=1, base_url="http://test")
    resp = HtmlResponse(url="http://test/search?q=耳机&page=1", body=html, encoding="utf-8")
    assert all(isinstance(o, dict) for o in spider.parse(resp, keyword="耳机", page=1))


def test_api_spider_fans_out_remaining_pages(client_v1: TestClient) -> None:
    token = client_v1.get("/api/token").json()["token"]
    body = client_v1.get("/api/search", params={"q": "耳机"}, headers={"X-Token": token}).content
    spider = SearchApiSpider(keywords="耳机", max_pages=4, base_url="http://test")
    spider.token = token
    resp = TextResponse(url="http://test/api/search?q=耳机&page=1", body=body, encoding="utf-8")
    out = list(spider.parse_api(resp, keyword="耳机", page=1))
    pages = sorted(int(o.url.rsplit("=", 1)[1]) for o in out if not isinstance(o, dict))
    assert pages == [2, 3, 4]  # 第 1 页之后其余页一次性发出


def test_api_spider_refreshes_token_on_401() -> None:
    spider = SearchApiSpider(keywords="耳机", base_url="http://test")
    spider.crawler = MagicMock()
    resp = TextResponse(url="http://test/api/search?q=x&page=2", status=401, body=b"{}", encoding="utf-8")
    out = list(spider.parse_api(resp, keyword="耳机", page=2))
    assert len(out) == 1 and out[0].url.endswith("/api/token")
    assert out[0].cb_kwargs["pending"] == [("耳机", 2)]


def test_mock_site_rate_limit() -> None:
    c = make_client(rate_limit_per_sec=3)
    codes = [c.get("/search", params={"q": "耳机"}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_mock_site_guards(client_v1: TestClient) -> None:
    assert client_v1.get("/", headers={"User-Agent": ""}).status_code == 403
    assert client_v1.get("/api/search", headers={"X-Token": "1.bad"}).status_code == 401
    assert "Disallow: /admin/" in client_v1.get("/robots.txt").text


def test_admin_requires_login(client_v1: TestClient) -> None:
    r = client_v1.get("/admin/reports/download?type=sales&date=2026-12-01", follow_redirects=False)
    assert r.status_code == 303 and "/admin/login" in r.headers["location"]
