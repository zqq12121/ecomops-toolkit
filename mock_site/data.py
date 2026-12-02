"""模拟电商站的确定性假数据：商品、价格波动、搜索排名、广告位、运营报表。

所有随机性都由固定种子 + 时间片(tick)决定，保证同一时间片内结果可复现，
跨时间片价格/排名会变化，用于演示增量采集与价格历史。
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
import random
from dataclasses import dataclass
from datetime import date
from typing import Any

CATEGORIES: list[str] = ["手机", "耳机", "键盘", "显示器", "充电器", "数据线", "鼠标", "移动电源"]
BRANDS: list[str] = ["极光", "星河", "青柠", "山海", "木星", "北辰", "云帆", "知秋"]
SHOPS: list[str] = ["极光官方旗舰店", "星河数码专营店", "青柠电子", "山海优选", "木星自营", "北辰数码", "云帆3C馆", "知秋生活馆"]
EDITIONS: list[str] = ["标准版", "Pro", "Max", "青春版", "旗舰版"]
BASE_PRICE: dict[str, int] = {
    "手机": 1999, "耳机": 299, "键盘": 399, "显示器": 1299,
    "充电器": 99, "数据线": 39, "鼠标": 129, "移动电源": 159,
}
PAGE_SIZE = 20
AD_POSITIONS: tuple[int, int] = (0, 7)  # 每页第 1 位、第 8 位为广告位
ORGANIC_PER_PAGE = PAGE_SIZE - len(AD_POSITIONS)
HOME_AD_SLOTS: list[str] = ["焦点图-1", "焦点图-2", "焦点图-3", "猜你喜欢-1", "猜你喜欢-2", "猜你喜欢-3"]
DISCOUNT_LEVELS: list[float] = [1.0, 1.0, 1.0, 0.95, 0.9]


@dataclass(frozen=True)
class Product:
    id: str
    title: str
    category: str
    shop: str
    base_price: float
    original_price: float
    sales: int
    score: float


def stable_hash(*parts: object) -> int:
    return int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


def build_products(n_per_category: int = 120) -> list[Product]:
    rnd = random.Random(42)
    products: list[Product] = []
    idx = 10001
    for cat in CATEGORIES:
        for _ in range(n_per_category):
            brand = rnd.choice(BRANDS)
            model = f"{rnd.choice('XSNPRV')}{rnd.randint(1, 99)}"
            base = round(BASE_PRICE[cat] * rnd.uniform(0.6, 1.8)) - 0.01
            products.append(Product(
                id=f"P{idx}",
                title=f"{brand}{cat} {model} {rnd.choice(EDITIONS)}",
                category=cat,
                shop=rnd.choice(SHOPS),
                base_price=base,
                original_price=float(round(base * rnd.uniform(1.1, 1.4))),
                sales=min(int(rnd.paretovariate(1.2) * 300), 200000),
                score=round(rnd.uniform(4.0, 5.0), 2),
            ))
            idx += 1
    return products


PRODUCTS: list[Product] = build_products()
BY_ID: dict[str, Product] = {p.id: p for p in PRODUCTS}


def price_at(p: Product, tick: int) -> float:
    """同一 tick 内价格固定；跨 tick 约 40% 概率出现折扣变化。"""
    level = DISCOUNT_LEVELS[stable_hash(p.id, tick, "price") % len(DISCOUNT_LEVELS)]
    return round(p.base_price * level, 2)


def format_sales(n: int, version: str) -> str:
    if n >= 10000:
        text = f"{n / 10000:.1f}万+"
    elif n >= 100:
        text = f"{n // 100 * 100}+"
    else:
        text = str(n)
    return f"月销 {text}" if version == "v1" else f"已售{text}"


def search(q: str, page: int, tick: int) -> tuple[list[dict[str, Any]], int]:
    """返回 (当前页条目, 总页数)。条目含 product/price/rank/is_ad。"""
    matched = [p for p in PRODUCTS if not q or q in p.title]
    if not matched:
        return [], 0
    organic = sorted(
        matched,
        key=lambda p: -(p.sales * p.score * (1 + (stable_hash(p.id, tick, "rank") % 100) / 1000)),
    )
    total_pages = math.ceil(len(organic) / ORGANIC_PER_PAGE)
    if page < 1 or page > total_pages:
        return [], total_pages
    ad_pool = sorted(matched, key=lambda p: stable_hash(p.id, tick, "ad"))
    start = (page - 1) * ORGANIC_PER_PAGE
    rows: list[tuple[Product, bool]] = [(p, False) for p in organic[start:start + ORGANIC_PER_PAGE]]
    for n, pos in enumerate(AD_POSITIONS):
        ad = ad_pool[((page - 1) * len(AD_POSITIONS) + n) % len(ad_pool)]
        rows.insert(min(pos, len(rows)), (ad, True))
    base_rank = (page - 1) * PAGE_SIZE
    return [
        {"product": p, "price": price_at(p, tick), "rank": base_rank + i + 1, "is_ad": is_ad}
        for i, (p, is_ad) in enumerate(rows)
    ], total_pages


def home_ads(tick: int) -> list[dict[str, Any]]:
    picked = sorted(PRODUCTS, key=lambda p: stable_hash(p.id, tick, "home"))[: len(HOME_AD_SLOTS)]
    return [
        {"slot": slot, "position": i + 1, "product": p, "price": price_at(p, tick)}
        for i, (slot, p) in enumerate(zip(HOME_AD_SLOTS, picked))
    ]


def initial_configs() -> dict[str, dict[str, Any]]:
    return {
        p.id: {
            "product_id": p.id,
            "title": p.title,
            "category": p.category,
            "status": "上架",
            "promo_price": round(p.base_price, 2),
            "stock_alert": 50,
            "ad_bid": round(0.5 + stable_hash(p.id, "bid") % 300 / 100, 2),
        }
        for p in PRODUCTS
    }


# ---------------- 运营后台报表（故意带脏数据） ----------------

def _dirty_date(d: date, rnd: random.Random) -> str:
    return rnd.choice([d.strftime("%Y-%m-%d"), d.strftime("%Y/%m/%d"), d.strftime("%Y%m%d")])


def _dirty_money(v: float, rnd: random.Random) -> str:
    r = rnd.random()
    if r < 0.02:
        return ""
    if r < 0.5:
        return f"￥{v:,.2f}"
    return f"{v:.1f}"


def sales_report_csv(day: date) -> bytes:
    """销售日报：GBK 编码，混合日期/金额格式，含重复行、负数、缺失类目。"""
    rnd = random.Random(stable_hash("sales", day.isoformat()))
    rows: list[list[str]] = []
    for p in rnd.sample(PRODUCTS, 60):
        qty = rnd.randint(1, 50)
        if rnd.random() < 0.01:
            qty = -qty
        amount = qty * price_at(p, stable_hash(day.isoformat()) % 1000)
        refund = amount * rnd.uniform(0.05, 0.3) if rnd.random() < 0.1 else 0.0
        name = f"  {p.title} " if rnd.random() < 0.2 else p.title
        category = "" if rnd.random() < 0.03 else p.category
        row = [_dirty_date(day, rnd), p.id, name, category, str(qty),
               _dirty_money(amount, rnd), _dirty_money(refund, rnd) if refund else ""]
        rows.append(row)
        if rnd.random() < 0.03:
            rows.append(list(row))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["订单日期", "商品ID", "商品名称", "类目", "销量", "销售额", "退款额"])
    w.writerows(rows)
    return buf.getvalue().encode("gbk")


def traffic_report_csv(day: date) -> bytes:
    """流量日报：UTF-8 BOM，转化率格式混用(3.2% / 0.032)，访客数带千分位。"""
    rnd = random.Random(stable_hash("traffic", day.isoformat()))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["日期", "商品ID", "访客数", "浏览量", "加购数", "转化率"])
    for p in rnd.sample(PRODUCTS, 80):
        uv = rnd.randint(50, 5000)
        pv = int(uv * rnd.uniform(1.2, 3.5))
        cart = int(uv * rnd.uniform(0.02, 0.15))
        cvr = rnd.uniform(0.005, 0.08)
        uv_text = f"{uv:,}" if rnd.random() < 0.3 else str(uv)
        cvr_text = f"{cvr * 100:.2f}%" if rnd.random() < 0.5 else f"{cvr:.4f}"
        if rnd.random() < 0.02:
            cvr_text = ""
        w.writerow([_dirty_date(day, rnd), p.id, uv_text, str(pv), str(cart), cvr_text])
    return buf.getvalue().encode("utf-8-sig")
