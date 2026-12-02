"""Selenium 采集 JS 动态渲染页（基线方案），以及其它模块共用的浏览器工厂。"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from ecomops.collect.spiders import DEFAULT_KEYWORDS
from ecomops.config import get_settings
from ecomops.extract import load_selectors, parse_list_bs4
from ecomops.monitor import QualityTracker, emit_alerts
from ecomops.parsing import normalize_search_item
from ecomops.storage import finish_batch, save_items, start_batch

logger = logging.getLogger("ecomops.selenium")


def make_driver(headless: bool | None = None, download_dir: Path | None = None) -> webdriver.Chrome:
    """创建 Chrome；驱动由 Selenium Manager 自动匹配下载。"""
    s = get_settings()
    opts = Options()
    if s.headless if headless is None else headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1366,900")
    opts.add_argument(f"--user-agent={s.user_agent}")
    if download_dir:
        opts.add_experimental_option("prefs", {"download.default_directory": str(download_dir.resolve()),
                                               "download.prompt_for_download": False})
    driver = webdriver.Chrome(options=opts)
    driver.set_page_load_timeout(30)
    return driver


def crawl_search_selenium(keywords: list[str] | None = None, max_pages: int = 3,
                          headless: bool | None = None) -> dict[str, Any]:
    """逐页打开 /m/search，等 JS 渲染完成后用 BeautifulSoup 解析 page_source。"""
    s = get_settings()
    keywords = keywords or DEFAULT_KEYWORDS
    conf = load_selectors()["search_page"]
    ready_css = ", ".join(conf["item"] + [".empty"])
    batch_id = start_batch("search_selenium", "mock")
    tracker = QualityTracker()
    items: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    driver = make_driver(headless)
    try:
        for kw in keywords:
            for page in range(1, max_pages + 1):
                driver.get(f"{s.base_url}/m/search?q={quote(kw)}&page={page}")
                WebDriverWait(driver, 15).until(lambda d: d.find_elements(By.CSS_SELECTOR, ready_css))
                records, next_url = parse_list_bs4(driver.page_source, "search_page")
                for r in records:
                    item = normalize_search_item(r, keyword=kw, page=page, source="mock")
                    tracker.add(item)
                    items.append(item)
                if not next_url:
                    break
    finally:
        driver.quit()
    stats = save_items(items, batch_id)
    finish_batch(batch_id, len(items), "success" if items else "empty")
    alerts = tracker.evaluate()
    emit_alerts(alerts, batch_id)
    return {"spider": "search_selenium", "elapsed_sec": round(time.perf_counter() - t0, 2), "batch_id": batch_id,
            "items": len(items), **stats, "quality": {**tracker.summary(), "alerts": [a.message for a in alerts]}}
