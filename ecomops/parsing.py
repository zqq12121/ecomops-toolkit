"""字段标准化：价格、销量、排名等文本 → 结构化数值。所有采集方式共用。"""
from __future__ import annotations

import re
from typing import Any

_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def parse_price(text: Any) -> float | None:
    """'¥1,299.00' / '1299' / '£51.77' / 1299.0 → 1299.0"""
    if text is None or text == "":
        return None
    if isinstance(text, (int, float)):
        return round(float(text), 2)
    m = _NUMBER.search(str(text).replace(",", ""))
    return round(float(m.group()), 2) if m else None


def parse_sales(text: Any) -> int | None:
    """'月销 1.2万+' → 12000；'已售3000+' → 3000；'86' → 86"""
    if text is None or text == "":
        return None
    if isinstance(text, (int, float)):
        return int(text)
    s = str(text).replace(",", "")
    m = _NUMBER.search(s)
    if not m:
        return None
    value = float(m.group())
    if "万" in s[m.end():m.end() + 2]:
        value *= 10000
    return int(value)


def parse_int(text: Any) -> int | None:
    if text is None or text == "":
        return None
    m = _NUMBER.search(str(text))
    return int(float(m.group())) if m else None


def parse_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return bool(value)


def normalize_search_item(raw: dict[str, Any], *, keyword: str, page: int, source: str) -> dict[str, Any]:
    """把任意来源（HTML/接口/Selenium）的原始记录统一成同一结构。"""
    return {
        "item_type": "search",
        "source": source,
        "keyword": keyword,
        "page": page,
        "product_id": (raw.get("product_id") or "").strip() or None,
        "title": (raw.get("title") or "").strip() or None,
        "price": parse_price(raw.get("price")),
        "original_price": parse_price(raw.get("original_price")),
        "shop": (raw.get("shop") or "").strip() or None,
        "sales": parse_sales(raw.get("sales")),
        "rank": parse_int(raw.get("rank")),
        "is_ad": parse_bool(raw.get("is_ad")),
        "_fallbacks": raw.get("_fallbacks", []),
    }


def normalize_ad_item(raw: dict[str, Any], *, source: str) -> dict[str, Any]:
    return {
        "item_type": "home_ad",
        "source": source,
        "slot_name": (raw.get("slot_name") or "").strip() or None,
        "position": parse_int(raw.get("position")),
        "product_id": (raw.get("product_id") or "").strip() or None,
        "title": (raw.get("title") or "").strip() or None,
        "price": parse_price(raw.get("price")),
        "shop": (raw.get("shop") or "").strip() or None,
        "_fallbacks": raw.get("_fallbacks", []),
    }
