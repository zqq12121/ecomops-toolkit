"""标准化文档生成：Excel 运营报表（多 sheet + 格式）与 Word 运营周报。"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ecomops.reports.cleaner import CleanResult

HEADER_FILL = PatternFill("solid", fgColor="FF5000")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def summarize(sales: CleanResult, traffic: CleanResult) -> dict[str, Any]:
    s, t = sales.data, traffic.data
    gmv = float(s["amount"].sum()) if len(s) else 0.0
    refund = float(s["refund"].sum()) if len(s) else 0.0
    visitors = int(t["visitors"].sum()) if len(t) else 0
    qty = int(s["qty"].sum()) if len(s) else 0
    kpis = {
        "销售额(GMV)": round(gmv, 2),
        "退款额": round(refund, 2),
        "净销售额": round(gmv - refund, 2),
        "销量(件)": qty,
        "动销商品数": int(s["product_id"].nunique()) if len(s) else 0,
        "访客数": visitors,
        "加购数": int(t["cart_adds"].sum()) if len(t) else 0,
        "加权转化率": round(float((t["cvr"] * t["visitors"]).sum() / visitors), 4) if visitors else 0.0,
        "退款率": round(refund / gmv, 4) if gmv else 0.0,
    }
    by_day = (s.groupby(s["date"].dt.date).agg(销售额=("amount", "sum"), 销量=("qty", "sum"), 净销售额=("net_amount", "sum"))
              .round(2).reset_index().rename(columns={"date": "日期"})) if len(s) else pd.DataFrame()
    by_category = (s.groupby("category").agg(销售额=("amount", "sum"), 销量=("qty", "sum"), 商品数=("product_id", "nunique"))
                   .sort_values("销售额", ascending=False).round(2).reset_index().rename(columns={"category": "类目"})) if len(s) else pd.DataFrame()
    if len(by_category):
        by_category["占比"] = (by_category["销售额"] / by_category["销售额"].sum()).round(4)
    top = (s.groupby(["product_id", "title"]).agg(销售额=("amount", "sum"), 销量=("qty", "sum"))
           .sort_values("销售额", ascending=False).head(20).round(2).reset_index()
           .rename(columns={"product_id": "商品ID", "title": "商品名称"})) if len(s) else pd.DataFrame()
    return {"kpis": kpis, "by_day": by_day, "by_category": by_category, "top": top,
            "quality": {"销售报表": sales.stats, "流量报表": traffic.stats}}


def _format_sheet(ws: Any, percent_cols: tuple[str, ...] = (), money_cols: tuple[str, ...] = ()) -> None:
    headers = [c.value for c in ws[1]]
    for cell in ws[1]:
        cell.fill, cell.font, cell.alignment = HEADER_FILL, HEADER_FONT, Alignment(horizontal="center")
    for i, h in enumerate(headers, start=1):
        letter = get_column_letter(i)
        width = max([len(str(h)) * 2] + [len(str(c.value or "")) for c in ws[letter][1:200]]) + 2
        ws.column_dimensions[letter].width = min(max(width, 10), 50)
        fmt = "0.00%" if h in percent_cols else "#,##0.00" if h in money_cols else None
        if fmt:
            for c in ws[letter][1:]:
                c.number_format = fmt
    ws.freeze_panes = "A2"


def build_excel(summary: dict[str, Any], sales: CleanResult, traffic: CleanResult, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    kpi_df = pd.DataFrame(list(summary["kpis"].items()), columns=["指标", "数值"])
    quality_df = pd.DataFrame(summary["quality"]).T.reset_index().rename(columns={"index": "报表"})
    sales_detail = sales.data.assign(date=sales.data["date"].dt.date).rename(columns={
        "date": "日期", "product_id": "商品ID", "title": "商品名称", "category": "类目",
        "qty": "销量", "amount": "销售额", "refund": "退款额", "net_amount": "净销售额"})
    issues = pd.concat([sales.issues.assign(来源="销售报表"), traffic.issues.assign(来源="流量报表")], ignore_index=True)
    issues = issues.astype(str)
    money = ("销售额", "退款额", "净销售额")
    with pd.ExcelWriter(out_path, engine="openpyxl") as w:
        kpi_df.to_excel(w, sheet_name="核心指标", index=False)
        quality_df.to_excel(w, sheet_name="数据质量", index=False)
        summary["by_day"].to_excel(w, sheet_name="日趋势", index=False)
        summary["by_category"].to_excel(w, sheet_name="类目分析", index=False)
        summary["top"].to_excel(w, sheet_name="商品TOP20", index=False)
        sales_detail.to_excel(w, sheet_name="销售明细", index=False)
        issues.to_excel(w, sheet_name="异常数据", index=False)
        _format_sheet(w.sheets["核心指标"])
        _format_sheet(w.sheets["数据质量"])
        _format_sheet(w.sheets["日趋势"], money_cols=money)
        _format_sheet(w.sheets["类目分析"], percent_cols=("占比",), money_cols=money)
        _format_sheet(w.sheets["商品TOP20"], money_cols=money)
        _format_sheet(w.sheets["销售明细"], money_cols=money)
        _format_sheet(w.sheets["异常数据"])
    return out_path


def build_docx(summary: dict[str, Any], start: date, end: date, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    k = summary["kpis"]
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "微软雅黑"
    style.font.size = Pt(10.5)
    title = doc.add_heading(f"运营数据周报（{start.isoformat()} ~ {end.isoformat()}）", level=1)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph(f"生成时间：{datetime.now():%Y-%m-%d %H:%M}　数据来源：运营后台销售/流量日报（自动下载并清洗）")

    doc.add_heading("一、核心结论", level=2)
    top_cat = summary["by_category"].iloc[0] if len(summary["by_category"]) else None
    lines = [
        f"本期 GMV {k['销售额(GMV)']:,.2f} 元，净销售额 {k['净销售额']:,.2f} 元，退款率 {k['退款率']:.2%}。",
        f"访客 {k['访客数']:,} 人，加权转化率 {k['加权转化率']:.2%}，动销商品 {k['动销商品数']} 个。",
    ]
    if top_cat is not None:
        lines.append(f"贡献最大的类目为「{top_cat['类目']}」，销售额 {top_cat['销售额']:,.2f} 元，占比 {top_cat['占比']:.1%}。")
    for line in lines:
        doc.add_paragraph(line, style="List Bullet")

    def add_table(df: pd.DataFrame, heading: str, money_cols: tuple[str, ...] = (), pct_cols: tuple[str, ...] = ()) -> None:
        doc.add_heading(heading, level=2)
        table = doc.add_table(rows=1, cols=len(df.columns))
        table.style = "Light Grid Accent 2"
        for i, c in enumerate(df.columns):
            table.rows[0].cells[i].text = str(c)
        for _, row in df.iterrows():
            cells = table.add_row().cells
            for i, c in enumerate(df.columns):
                v = row[c]
                cells[i].text = f"{v:,.2f}" if c in money_cols else f"{v:.1%}" if c in pct_cols else str(v)

    add_table(summary["by_category"], "二、类目表现", money_cols=("销售额",), pct_cols=("占比",))
    add_table(summary["top"].head(10), "三、商品 TOP10", money_cols=("销售额",))
    doc.add_heading("四、数据质量说明", level=2)
    for name, st in summary["quality"].items():
        doc.add_paragraph(f"{name}：输入 {st['输入行数']} 行，去除重复 {st['重复行']} 行，隔离异常 {st['异常行']} 行，"
                          f"有效 {st['有效行']} 行。异常明细见 Excel「异常数据」页。", style="List Bullet")
    doc.save(str(out_path))
    return out_path
