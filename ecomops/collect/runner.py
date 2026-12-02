"""在当前进程里运行一个 Scrapy 爬虫（每个进程只能启动一次 reactor，CLI 每条命令一个进程）。"""
from __future__ import annotations

import time
from typing import Any

from scrapy.crawler import CrawlerProcess

from ecomops.collect.spiders import SPIDERS
from ecomops.config import get_settings


def scrapy_settings() -> dict[str, Any]:
    s = get_settings()
    return {
        "USER_AGENT": s.user_agent,
        "ROBOTSTXT_OBEY": True,
        "CONCURRENT_REQUESTS": s.concurrent_requests,
        "CONCURRENT_REQUESTS_PER_DOMAIN": s.concurrent_requests,
        "DOWNLOAD_DELAY": s.download_delay,
        "DOWNLOAD_TIMEOUT": 20,
        "RETRY_TIMES": 2,
        "RETRY_HTTP_CODES": [500, 502, 503, 504, 408],  # 429 交给 RateLimitBackoffMiddleware
        "RATE_LIMIT_MAX_RETRIES": 5,
        "DOWNLOADER_MIDDLEWARES": {"ecomops.collect.scrapy_ext.RateLimitBackoffMiddleware": 560},
        "ITEM_PIPELINES": {
            "ecomops.collect.scrapy_ext.QualityPipeline": 300,
            "ecomops.collect.scrapy_ext.StoragePipeline": 400,
        },
        "LOG_LEVEL": "WARNING",
        "TELNETCONSOLE_ENABLED": False,
    }


def run_spider(name: str, **kwargs: Any) -> dict[str, Any]:
    if name not in SPIDERS:
        raise ValueError(f"未知爬虫 {name}，可选：{', '.join(SPIDERS)}")
    process = CrawlerProcess(scrapy_settings())
    crawler = process.create_crawler(SPIDERS[name])
    t0 = time.perf_counter()
    process.crawl(crawler, **kwargs)
    process.start()
    spider = crawler.spider
    stats = crawler.stats.get_stats() if crawler.stats else {}
    return {
        "spider": name,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "requests": stats.get("downloader/request_count", 0),
        "rate_limited": stats.get("ecomops/rate_limited", 0),
        **getattr(spider, "storage_stats", {}),
        "quality": getattr(spider, "quality", {}),
    }
