"""Scrapy 扩展：429 自适应降速中间件、质量校验管道、入库管道。"""
from __future__ import annotations

import logging
from typing import Any

from scrapy import Request
from scrapy.crawler import Crawler
from scrapy.exceptions import DropItem
from scrapy.http import Response

from ecomops.monitor import QualityTracker, emit_alerts
from ecomops.storage import finish_batch, save_items, start_batch

logger = logging.getLogger("ecomops.scrapy")


class RateLimitBackoffMiddleware:
    """自适应限速：遇到 429 把该域名的下载间隔翻倍（不超过 Retry-After），然后重试原请求；
    之后每次成功响应把间隔缩小 10%，逐步回到配置的 DOWNLOAD_DELAY。

    目的是"遵守对方限流"，而不是绕过它：不换 IP、不伪装，只降速。
    """

    def __init__(self, crawler: Crawler) -> None:
        self.crawler = crawler
        self.max_retries = crawler.settings.getint("RATE_LIMIT_MAX_RETRIES", 5)
        self.base_delay = crawler.settings.getfloat("DOWNLOAD_DELAY", 0.0)

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> "RateLimitBackoffMiddleware":
        return cls(crawler)

    def process_response(self, request: Request, response: Response) -> Request | Response:
        slot_key = request.meta.get("download_slot")
        slot = self.crawler.engine.downloader.slots.get(slot_key) if self.crawler.engine else None
        if response.status != 429:
            if slot is not None and slot.delay > self.base_delay:
                slot.delay = max(self.base_delay, slot.delay * 0.9)
            return response
        retries = request.meta.get("rl_retries", 0)
        if retries >= self.max_retries:
            logger.error("429 重试次数耗尽: %s", request.url)
            return response
        retry_after = float(response.headers.get(b"Retry-After", b"1").decode() or 1)
        if slot is not None:
            slot.delay = min(max(slot.delay * 2, 0.05), retry_after)
        self.crawler.stats.inc_value("ecomops/rate_limited")
        new = request.replace(dont_filter=True)
        new.meta["rl_retries"] = retries + 1
        return new


class QualityPipeline:
    """丢弃无主键记录，统计字段缺失与备用选择器命中，结束时生成告警。"""

    def __init__(self, crawler: Crawler) -> None:
        self.crawler = crawler
        self.tracker: QualityTracker | None = None

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> "QualityPipeline":
        return cls(crawler)

    def open_spider(self) -> None:
        self.tracker = QualityTracker(getattr(self.crawler.spider, "required_fields"))

    def process_item(self, item: dict[str, Any]) -> dict[str, Any]:
        assert self.tracker is not None
        self.tracker.add(item)
        if not item.get("product_id"):
            raise DropItem("缺少 product_id")
        return item

    def close_spider(self) -> None:
        spider = self.crawler.spider
        assert self.tracker is not None
        extra = {"rate_limited": int(self.crawler.stats.get_value("ecomops/rate_limited", 0))}
        alerts = self.tracker.evaluate(extra)
        emit_alerts(alerts, getattr(spider, "batch_id", None))
        spider.quality = {**self.tracker.summary(), "alerts": [a.message for a in alerts]}


class StoragePipeline:
    """缓冲写库（每 500 条刷一次），记录采集批次。"""
    FLUSH_SIZE = 500

    def __init__(self, crawler: Crawler) -> None:
        self.crawler = crawler
        self.buffer: list[dict[str, Any]] = []
        self.count = 0
        self.batch_id = 0
        self.stats: dict[str, int] = {}

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> "StoragePipeline":
        return cls(crawler)

    def open_spider(self) -> None:
        spider = self.crawler.spider
        self.batch_id = start_batch(spider.name, getattr(spider, "source", "mock"))
        spider.batch_id = self.batch_id

    def process_item(self, item: dict[str, Any]) -> dict[str, Any]:
        self.buffer.append(item)
        self.count += 1
        if len(self.buffer) >= self.FLUSH_SIZE:
            self._flush()
        return item

    def _flush(self) -> None:
        for k, v in save_items(self.buffer, self.batch_id).items():
            self.stats[k] = self.stats.get(k, 0) + v
        self.buffer.clear()

    def close_spider(self) -> None:
        spider = self.crawler.spider
        self._flush()
        finish_batch(self.batch_id, self.count, "success" if self.count else "empty")
        spider.storage_stats = {"batch_id": self.batch_id, "items": self.count, **self.stats}
