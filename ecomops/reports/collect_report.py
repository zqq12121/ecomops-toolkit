"""数据采集报告：从数据库汇总采集批次、价格变化、广告位、告警，输出 Markdown。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from ecomops.db import get_engine


def md_table(df: pd.DataFrame) -> str:
    if df.empty:
        return "_（暂无数据）_\n"
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in df.itertuples(index=False):
        lines.append("| " + " | ".join("" if pd.isna(v) else str(v) for v in row) + " |")
    return "\n".join(lines) + "\n"


def build_collect_report(out_path: Path) -> Path:
    engine = get_engine()
    q = lambda sql: pd.read_sql(sql, engine)  # noqa: E731
    batches = q("SELECT id AS 批次, spider AS 爬虫, source AS 来源, started_at AS 开始时间, duration_sec AS 耗时秒, "
                "item_count AS 条数, status AS 状态 FROM crawl_batch ORDER BY id DESC LIMIT 15")
    batches["开始时间"] = pd.to_datetime(batches["开始时间"]).dt.strftime("%m-%d %H:%M:%S")
    overview = q("SELECT source AS 来源, COUNT(*) AS 商品数, ROUND(AVG(price), 2) AS 平均价 FROM product GROUP BY source")
    history = q("SELECT product_id, price, captured_at FROM price_history ORDER BY product_id, captured_at")
    changes = pd.DataFrame()
    if not history.empty:
        g = history.groupby("product_id")
        last2 = g.tail(2).groupby("product_id").agg(原价=("price", "first"), 现价=("price", "last"), 次数=("price", "size"))
        last2 = last2[last2["次数"] == 2].drop(columns="次数")
        last2["变动%"] = ((last2["现价"] - last2["原价"]) / last2["原价"] * 100).round(1)
        titles = q("SELECT product_id, title, shop FROM product").set_index("product_id")
        changes = (last2[last2["变动%"] != 0].join(titles).sort_values("变动%").head(10).reset_index()
                   .rename(columns={"product_id": "商品ID", "title": "商品名称", "shop": "店铺"}))
        changes = changes[["商品ID", "商品名称", "店铺", "原价", "现价", "变动%"]]
    ad_ratio = q("""SELECT r.keyword AS 关键词, COUNT(*) AS 展示位, SUM(CASE WHEN r.is_ad THEN 1 ELSE 0 END) AS 广告位
                    FROM rank_snapshot r WHERE r.batch_id = (SELECT MAX(batch_id) FROM rank_snapshot r2
                    JOIN crawl_batch b ON b.id = r2.batch_id WHERE b.source = 'mock') GROUP BY r.keyword""")
    if not ad_ratio.empty:
        ad_ratio["广告占比"] = (ad_ratio["广告位"] / ad_ratio["展示位"]).map("{:.1%}".format)
    ad_shops = q("""SELECT p.shop AS 店铺, COUNT(*) AS 广告曝光次数 FROM rank_snapshot r JOIN product p
                    ON p.product_id = r.product_id WHERE r.is_ad GROUP BY p.shop ORDER BY 广告曝光次数 DESC LIMIT 8""")
    home_ads = q("""SELECT slot_name AS 广告位, product_id AS 商品ID, title AS 商品名称, price AS 价格, shop AS 店铺
                    FROM ad_slot WHERE batch_id = (SELECT MAX(batch_id) FROM ad_slot) ORDER BY position""")
    alerts = q("SELECT created_at AS 时间, level AS 级别, code AS 类型, message AS 内容, batch_id AS 批次 "
               "FROM alert ORDER BY id DESC LIMIT 10")
    if not alerts.empty:
        alerts["时间"] = pd.to_datetime(alerts["时间"]).dt.strftime("%m-%d %H:%M:%S")

    md = [f"# 数据采集报告\n\n> 自动生成于 {datetime.now():%Y-%m-%d %H:%M}，数据来自 `ecomops` 数据库。\n",
          "## 1. 数据概览\n", md_table(overview),
          "## 2. 最近采集批次\n", md_table(batches),
          "## 3. 价格变动 TOP10（降价优先）\n", "只在价格变化时写入 `price_history`（增量），这里对比每个商品最近两次价格。\n\n",
          md_table(changes),
          "## 4. 搜索结果广告占比（最近一批）\n", md_table(ad_ratio),
          "## 5. 搜索广告曝光店铺 TOP8\n", md_table(ad_shops),
          "## 6. 首页广告位（最近一批）\n", md_table(home_ads),
          "## 7. 最近告警\n", md_table(alerts)]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(md), encoding="utf-8")
    return out_path
