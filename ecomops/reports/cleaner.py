"""报表清洗：编码自动识别、列名标准化、日期/金额/百分比统一、去重、异常行隔离。"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

SALES_COLUMNS: dict[str, str] = {"订单日期": "date", "商品ID": "product_id", "商品名称": "title", "类目": "category",
                                 "销量": "qty", "销售额": "amount", "退款额": "refund"}
TRAFFIC_COLUMNS: dict[str, str] = {"日期": "date", "商品ID": "product_id", "访客数": "visitors", "浏览量": "pv",
                                   "加购数": "cart_adds", "转化率": "cvr"}


@dataclass
class CleanResult:
    data: pd.DataFrame
    issues: pd.DataFrame
    stats: dict[str, Any] = field(default_factory=dict)


def read_csv_auto(path: Path) -> pd.DataFrame:
    """依次尝试 UTF-8(BOM) / GBK / GB18030，全部按字符串读入，避免类型被猜错。"""
    for enc in ("utf-8-sig", "gbk", "gb18030"):
        try:
            return pd.read_csv(path, encoding=enc, dtype=str, keep_default_na=False)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"无法识别编码: {path}")


def parse_dates(s: pd.Series) -> pd.Series:
    """'2026/12/01' / '20261201' / '2026-12-01' → datetime"""
    t = s.str.strip().str.replace("/", "-", regex=False)
    t = t.where(~t.str.fullmatch(r"\d{8}"), t.str[:4] + "-" + t.str[4:6] + "-" + t.str[6:])
    return pd.to_datetime(t, format="%Y-%m-%d", errors="coerce")


def parse_money(s: pd.Series) -> pd.Series:
    """'￥20,168.55' / '1844.6' / '' → float / NaN"""
    return pd.to_numeric(s.str.replace(r"[￥¥,\s]", "", regex=True), errors="coerce")


def parse_number(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.str.replace(r"[,\s]", "", regex=True), errors="coerce")


def parse_percent(s: pd.Series) -> pd.Series:
    """'3.21%' → 0.0321；'0.0321' → 0.0321"""
    t = s.str.strip()
    pct = t.str.endswith("%")
    num = pd.to_numeric(t.str.rstrip("%"), errors="coerce")
    return num.where(~pct, num / 100)


def _prepare(df: pd.DataFrame, columns: dict[str, str]) -> pd.DataFrame:
    missing = set(columns) - set(df.columns)
    if missing:
        raise ValueError(f"报表缺少列: {', '.join(sorted(missing))}（报表格式可能已变更）")
    df = df.rename(columns=columns)[list(columns.values())].copy()
    for c in df.columns:
        df[c] = df[c].astype(str).str.strip()
    return df


def _split_issues(df: pd.DataFrame, rules: dict[str, pd.Series]) -> tuple[pd.DataFrame, pd.DataFrame]:
    reason = pd.Series("", index=df.index)
    for name, mask in rules.items():
        reason = reason.where(~mask, reason + name + ";")
    bad = reason != ""
    issues = df[bad].copy()
    issues["问题"] = reason[bad].str.rstrip(";")
    return df[~bad].copy(), issues


def clean_sales(raw: pd.DataFrame) -> CleanResult:
    df = _prepare(raw, SALES_COLUMNS)
    rows_in = len(df)
    dup = int(df.duplicated().sum())
    df = df.drop_duplicates()
    df["date"] = parse_dates(df["date"])
    df["qty"] = parse_number(df["qty"])
    df["amount"] = parse_money(df["amount"])
    df["refund"] = parse_money(df["refund"].replace("", "0"))
    # 类目缺失：先用同商品其它行补，补不上记为"未知"
    df["category"] = df["category"].replace("", pd.NA)
    df["category"] = df.groupby("product_id")["category"].transform(lambda s: s.ffill().bfill()).fillna("未知")
    df, issues = _split_issues(df, {
        "日期无法解析": df["date"].isna(),
        "销量非法": df["qty"].isna() | (df["qty"] < 0),
        "销售额缺失": df["amount"].isna(),
    })
    df["qty"] = df["qty"].astype(int)
    df["net_amount"] = (df["amount"] - df["refund"]).round(2)
    return CleanResult(df.reset_index(drop=True), issues, {
        "输入行数": rows_in, "重复行": dup, "异常行": len(issues), "有效行": len(df)})


def clean_traffic(raw: pd.DataFrame) -> CleanResult:
    df = _prepare(raw, TRAFFIC_COLUMNS)
    rows_in = len(df)
    dup = int(df.duplicated().sum())
    df = df.drop_duplicates()
    df["date"] = parse_dates(df["date"])
    for c in ("visitors", "pv", "cart_adds"):
        df[c] = parse_number(df[c])
    df["cvr"] = parse_percent(df["cvr"])
    df, issues = _split_issues(df, {
        "日期无法解析": df["date"].isna(),
        "访客数非法": df["visitors"].isna() | (df["visitors"] < 0),
        "转化率缺失": df["cvr"].isna(),
    })
    for c in ("visitors", "pv", "cart_adds"):
        df[c] = df[c].fillna(0).astype(int)
    return CleanResult(df.reset_index(drop=True), issues, {
        "输入行数": rows_in, "重复行": dup, "异常行": len(issues), "有效行": len(df)})


def load_and_clean(paths: Iterable[Path]) -> tuple[CleanResult, CleanResult]:
    """按文件名前缀（sales_/traffic_）分组读取并清洗。"""
    groups: dict[str, list[pd.DataFrame]] = {"sales": [], "traffic": []}
    for p in paths:
        kind = p.name.split("_", 1)[0]
        if kind in groups:
            groups[kind].append(read_csv_auto(p))
    sales = pd.concat(groups["sales"], ignore_index=True) if groups["sales"] else pd.DataFrame(columns=list(SALES_COLUMNS))
    traffic = pd.concat(groups["traffic"], ignore_index=True) if groups["traffic"] else pd.DataFrame(columns=list(TRAFFIC_COLUMNS))
    return clean_sales(sales), clean_traffic(traffic)
