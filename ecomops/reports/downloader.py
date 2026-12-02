"""运营后台报表批量下载：Selenium 登录 → 把登录态交给 requests → 多线程并发下载。

浏览器只负责"难"的登录环节，下载走 HTTP，比逐个点击下载快一个数量级。
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from ecomops.collect.selenium_crawler import make_driver
from ecomops.config import get_settings

logger = logging.getLogger("ecomops.reports")


class LoginError(RuntimeError):
    pass


@dataclass(frozen=True)
class ReportLink:
    type: str
    day: str
    url: str

    @property
    def filename(self) -> str:
        return f"{self.type}_{self.day}.csv"


def _check_credentials() -> tuple[str, str]:
    s = get_settings()
    if not s.admin_user or not s.admin_password:
        raise LoginError("未配置 ADMIN_USER / ADMIN_PASSWORD 环境变量")
    return s.admin_user, s.admin_password


def login_browser(headless: bool | None = None) -> requests.Session:
    """用真实浏览器登录（适配有 JS / 验证逻辑的后台），再把 Cookie 迁移到 requests。"""
    s = get_settings()
    user, pwd = _check_credentials()
    driver = make_driver(headless)
    try:
        driver.get(f"{s.base_url}/admin/login")
        driver.find_element(By.ID, "username").send_keys(user)
        driver.find_element(By.ID, "password").send_keys(pwd)
        driver.find_element(By.ID, "login-btn").click()
        try:
            WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "admin-nav")))
        except Exception as e:
            raise LoginError("登录失败，请检查账号密码") from e
        session = requests.Session()
        session.headers["User-Agent"] = s.user_agent
        for c in driver.get_cookies():
            session.cookies.set(c["name"], c["value"], path=c.get("path", "/"))
        return session
    finally:
        driver.quit()


def login_http() -> requests.Session:
    """纯 HTTP 登录（无浏览器环境 / Docker 内使用）：先取 CSRF，再提交表单。"""
    s = get_settings()
    user, pwd = _check_credentials()
    session = requests.Session()
    session.headers["User-Agent"] = s.user_agent
    page = session.get(f"{s.base_url}/admin/login", timeout=10)
    csrf_input = BeautifulSoup(page.text, "lxml").select_one("input[name=csrf]")
    if csrf_input is None:
        raise LoginError("登录页结构异常：找不到 CSRF 字段")
    resp = session.post(f"{s.base_url}/admin/login", timeout=10,
                        data={"username": user, "password": pwd, "csrf": csrf_input["value"]})
    if "admin-nav" not in resp.text:
        raise LoginError("登录失败，请检查账号密码")
    return session


def list_report_links(session: requests.Session, start: date, end: date,
                      types: tuple[str, ...] = ("sales", "traffic")) -> list[ReportLink]:
    s = get_settings()
    resp = session.get(f"{s.base_url}/admin/reports", params={"start": start.isoformat(), "end": end.isoformat()},
                       timeout=10)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")
    if soup.select_one("#admin-nav") is None:
        raise LoginError("登录态失效")
    return [
        ReportLink(type=str(a["data-type"]), day=str(a["data-date"]), url=s.base_url + str(a["href"]))
        for a in soup.select("a.report-link") if a["data-type"] in types
    ]


def download_reports(session: requests.Session, links: list[ReportLink], out_dir: Path,
                     workers: int = 4, force: bool = False) -> list[Path]:
    """并发下载；已存在的文件默认跳过（增量）。"""
    out_dir.mkdir(parents=True, exist_ok=True)

    def fetch(link: ReportLink) -> Path:
        path = out_dir / link.filename
        if path.exists() and not force:
            return path
        resp = session.get(link.url, timeout=20)
        resp.raise_for_status()
        if "text/csv" not in resp.headers.get("content-type", ""):
            raise LoginError(f"{link.filename} 下载结果不是 CSV，可能登录态已失效")
        path.write_bytes(resp.content)
        logger.info("已下载 %s", path.name)
        return path

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fetch, links))
