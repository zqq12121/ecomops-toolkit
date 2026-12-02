"""采集结果入库：商品 upsert、价格变化增量写入、排名/广告位快照。"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import select

from ecomops.db import AdSlot, CrawlBatch, PriceHistory, Product, RankSnapshot, session_scope


def start_batch(spider: str, source: str) -> int:
    with session_scope() as s:
        batch = CrawlBatch(spider=spider, source=source, started_at=datetime.now(), status="running")
        s.add(batch)
        s.flush()
        return batch.id


def finish_batch(batch_id: int, item_count: int, status: str = "success") -> None:
    with session_scope() as s:
        batch = s.get(CrawlBatch, batch_id)
        if batch is None:
            return
        batch.finished_at = datetime.now()
        batch.duration_sec = round((batch.finished_at - batch.started_at).total_seconds(), 3)
        batch.item_count = item_count
        batch.status = status


def save_items(items: Iterable[dict[str, Any]], batch_id: int) -> dict[str, int]:
    """写入一批记录，返回统计：新商品数、价格变化数、排名快照数、广告位数。"""
    items = [i for i in items if i.get("product_id")]
    stats = {"new_products": 0, "price_changes": 0, "ranks": 0, "ads": 0}
    if not items:
        return stats
    now = datetime.now()
    with session_scope() as s:
        ids = {i["product_id"] for i in items}
        products = {p.product_id: p for p in s.scalars(select(Product).where(Product.product_id.in_(ids)))}
        for it in items:
            pid = it["product_id"]
            price = it.get("price")
            p = products.get(pid)
            if p is None:
                p = Product(product_id=pid, source=it["source"], title=it.get("title") or "", first_seen_at=now,
                            last_seen_at=now)
                s.add(p)
                products[pid] = p
                stats["new_products"] += 1
                price_changed = price is not None
            else:
                price_changed = price is not None and (p.price is None or abs(p.price - price) > 1e-6)
            if price_changed:
                s.add(PriceHistory(product_id=pid, price=price, captured_at=now, batch_id=batch_id))
                stats["price_changes"] += 1
            p.title = it.get("title") or p.title
            p.shop = it.get("shop") or p.shop
            p.price = price if price is not None else p.price
            p.original_price = it.get("original_price") or p.original_price
            p.sales = it.get("sales") if it.get("sales") is not None else p.sales
            p.last_seen_at = now

            if it["item_type"] == "search":
                s.add(RankSnapshot(batch_id=batch_id, keyword=it["keyword"], page=it["page"], rank=it.get("rank") or 0,
                                   product_id=pid, price=price, is_ad=bool(it.get("is_ad")), captured_at=now))
                stats["ranks"] += 1
            elif it["item_type"] == "home_ad":
                s.add(AdSlot(batch_id=batch_id, slot_name=it.get("slot_name") or "", position=it.get("position") or 0,
                             product_id=pid, title=it.get("title") or "", price=price, shop=it.get("shop"),
                             captured_at=now))
                stats["ads"] += 1
    return stats
