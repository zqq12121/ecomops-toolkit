"""报表清洗 / 文档生成 / RPA 规则引擎。"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from openpyxl import load_workbook

from ecomops.reports.cleaner import load_and_clean, parse_dates, parse_money, parse_percent, read_csv_auto
from ecomops.reports.generator import build_docx, build_excel, summarize
from ecomops.rpa.rules import RULE_COLUMNS, Rule, RuleError, load_rules, plan_changes, write_template
from ecomops.rpa.runner import rollback_plan
from mock_site import data


@pytest.fixture
def report_files(tmp_path: Path) -> list[Path]:
    paths = []
    for d in (date(2026, 11, 29), date(2026, 11, 30)):
        for kind, fn in (("sales", data.sales_report_csv), ("traffic", data.traffic_report_csv)):
            p = tmp_path / f"{kind}_{d.isoformat()}.csv"
            p.write_bytes(fn(d))
            paths.append(p)
    return paths


def test_series_parsers() -> None:
    assert parse_dates(pd.Series(["2026/12/01", "20261201", "2026-12-01", "bad"])).dt.day.tolist()[:3] == [1, 1, 1]
    assert parse_dates(pd.Series(["bad"])).isna().all()
    assert parse_money(pd.Series(["￥20,168.55", "1844.6", ""])).tolist()[:2] == [20168.55, 1844.6]
    assert parse_percent(pd.Series(["3.21%", "0.0321"])).round(4).tolist() == [0.0321, 0.0321]


def test_read_csv_auto_handles_gbk(report_files: list[Path]) -> None:
    df = read_csv_auto(report_files[0])  # sales = GBK
    assert list(df.columns)[:2] == ["订单日期", "商品ID"]


def test_clean_results_are_consistent(report_files: list[Path]) -> None:
    sales, traffic = load_and_clean(report_files)
    s = sales.data
    assert sales.stats["输入行数"] == sales.stats["重复行"] + sales.stats["异常行"] + sales.stats["有效行"]
    assert not s.duplicated().any() and s["date"].notna().all() and (s["qty"] >= 0).all()
    assert s["amount"].notna().all() and (s["category"] != "").all()
    assert (s["title"] == s["title"].str.strip()).all()
    assert traffic.data["cvr"].between(0, 1).all()


def test_generate_excel_and_word(report_files: list[Path], tmp_path: Path) -> None:
    sales, traffic = load_and_clean(report_files)
    summary = summarize(sales, traffic)
    assert summary["kpis"]["净销售额"] == pytest.approx(summary["kpis"]["销售额(GMV)"] - summary["kpis"]["退款额"], abs=0.01)
    xlsx = build_excel(summary, sales, traffic, tmp_path / "r.xlsx")
    assert {"核心指标", "类目分析", "异常数据", "销售明细"} <= set(load_workbook(xlsx).sheetnames)
    assert build_docx(summary, date(2026, 11, 29), date(2026, 11, 30), tmp_path / "r.docx").stat().st_size > 0


def _configs() -> dict[str, dict[str, Any]]:
    return {
        "A": {"product_id": "A", "category": "耳机", "status": "上架", "promo_price": 100.0, "stock_alert": 50, "ad_bid": 1.0},
        "B": {"product_id": "B", "category": "耳机", "status": "上架", "promo_price": 200.0, "stock_alert": 50, "ad_bid": 2.0},
        "C": {"product_id": "C", "category": "鼠标", "status": "上架", "promo_price": 50.0, "stock_alert": 50, "ad_bid": 1.5},
    }


def test_plan_applies_rules_in_order_and_skips_noops() -> None:
    rules = [
        Rule("R1", "类目", "耳机", "promo_price", "decrease_pct", "10"),
        Rule("R2", "商品ID", "B", "promo_price", "set", "190"),     # 覆盖 R1 对 B 的结果
        Rule("R3", "全部", "", "stock_alert", "set", "50"),          # 与现值相同 → 不产生变更
        Rule("R4", "商品ID", "C", "status", "set", "下架"),
    ]
    plan = plan_changes(rules, _configs(), max_price_change_pct=30)
    got = {(c.product_id, c.field): (c.new, c.rule_id) for c in plan.changes}
    assert got == {("A", "promo_price"): (90.0, "R1"), ("B", "promo_price"): (190.0, "R2"),
                   ("C", "status"): ("下架", "R4")}
    assert plan.by_product().keys() == {"A", "B", "C"}


def test_plan_guardrail_rejects_large_price_change() -> None:
    plan = plan_changes([Rule("R1", "商品ID", "A", "promo_price", "decrease_pct", "50")], _configs(), 30)
    assert not plan.changes and "超过上限" in plan.rejected[0][1]


def test_template_roundtrip_and_validation(tmp_path: Path) -> None:
    assert len(load_rules(write_template(tmp_path / "rules.xlsx"))) == 5
    bad = tmp_path / "bad.xlsx"
    pd.DataFrame([["R1", "类目", "耳机", "价格", "设置", "abc", ""]], columns=RULE_COLUMNS).to_excel(bad, index=False)
    with pytest.raises(RuleError, match="第2行"):
        load_rules(bad)


def test_rollback_plan_reverses_successful_changes(tmp_path: Path) -> None:
    audit = tmp_path / "audit.csv"
    pd.DataFrame([
        {"run_id": "1", "product_id": "A", "field": "promo_price", "old_value": "100.00", "new_value": "90.00",
         "rule_id": "R1", "status": "success", "error": "", "screenshot": "", "time": ""},
        {"run_id": "1", "product_id": "B", "field": "ad_bid", "old_value": "2.00", "new_value": "2.40",
         "rule_id": "R2", "status": "failed", "error": "x", "screenshot": "", "time": ""},
    ]).to_csv(audit, index=False, encoding="utf-8-sig")
    plan = rollback_plan(audit)
    assert [(c.product_id, c.old, c.new) for c in plan.changes] == [("A", "90.00", "100.00")]
