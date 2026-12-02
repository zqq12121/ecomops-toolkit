"""入库（增量价格历史）与质量监控。"""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from ecomops.db import PriceHistory, RankSnapshot, session_scope
from ecomops.monitor import QualityTracker
from ecomops.storage import finish_batch, save_items, start_batch


def _item(pid: str, price: float | None, **kw: Any) -> dict[str, Any]:
    return {"item_type": "search", "source": "mock", "keyword": "测试", "page": 1, "product_id": pid,
            "title": "商品" + pid, "price": price, "shop": "店", "sales": 10, "rank": 1, "is_ad": False,
            "_fallbacks": [], **kw}


def test_price_history_is_incremental() -> None:
    b1 = start_batch("t", "mock")
    assert save_items([_item("T1", 10.0), _item("T2", 20.0)], b1)["price_changes"] == 2
    b2 = start_batch("t", "mock")
    stats = save_items([_item("T1", 10.0), _item("T2", 18.0)], b2)
    finish_batch(b2, 2)
    assert stats == {"new_products": 0, "price_changes": 1, "ranks": 2, "ads": 0}
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(PriceHistory).where(PriceHistory.product_id == "T2")) == 2
        assert s.scalar(select(func.count()).select_from(RankSnapshot).where(RankSnapshot.batch_id == b2)) == 2


def test_missing_price_does_not_create_history() -> None:
    b = start_batch("t", "mock")
    save_items([_item("T3", 5.0)], b)
    assert save_items([_item("T3", None)], b)["price_changes"] == 0


def test_quality_tracker_alerts() -> None:
    t = QualityTracker()
    for i in range(10):
        t.add(_item(f"Q{i}", None if i < 5 else 1.0, _fallbacks=["price"]))
    codes = {a.code for a in t.evaluate({"rate_limited": 2})}
    assert codes == {"FIELD_MISSING", "SELECTOR_FALLBACK", "RATE_LIMITED"}
    assert QualityTracker().evaluate()[0].code == "EMPTY_RESULT"
