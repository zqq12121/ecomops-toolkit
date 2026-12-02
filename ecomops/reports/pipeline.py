"""报表自动化一条龙：登录 → 下载 → 清洗 → 生成 Excel / Word。"""
from __future__ import annotations

import time
from datetime import date
from typing import Any

from ecomops.config import get_settings
from ecomops.reports.cleaner import load_and_clean
from ecomops.reports.downloader import download_reports, list_report_links, login_browser, login_http
from ecomops.reports.generator import build_docx, build_excel, summarize


def run_report_pipeline(start: date, end: date, login_mode: str = "browser", force: bool = False) -> dict[str, Any]:
    s = get_settings()
    t0 = time.perf_counter()
    session = login_browser() if login_mode == "browser" else login_http()
    links = list_report_links(session, start, end)
    paths = download_reports(session, links, s.data_dir / "reports_raw", force=force)
    t_download = time.perf_counter() - t0
    sales, traffic = load_and_clean(paths)
    summary = summarize(sales, traffic)
    tag = f"{start:%Y%m%d}_{end:%Y%m%d}"
    xlsx = build_excel(summary, sales, traffic, s.output_dir / f"运营报表_{tag}.xlsx")
    docx = build_docx(summary, start, end, s.output_dir / f"运营周报_{tag}.docx")
    return {
        "files_downloaded": len(paths),
        "download_sec": round(t_download, 2),
        "total_sec": round(time.perf_counter() - t0, 2),
        "quality": summary["quality"],
        "kpis": summary["kpis"],
        "excel": str(xlsx),
        "word": str(docx),
    }
