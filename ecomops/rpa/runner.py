"""RPA 执行器：Selenium 驱动运营后台，按变更计划逐商品修改配置。

可靠性设计：每个商品一次提交多个字段；失败自动重试（指数退避）；最终失败截图留证；
每条变更写审计 CSV + 数据库，可据此一键回滚；执行后重新读取后台做一致性校验。
"""
from __future__ import annotations

import csv
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any

from bs4 import BeautifulSoup
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from ecomops.collect.selenium_crawler import make_driver
from ecomops.config import get_settings
from ecomops.db import ConfigChangeLog, session_scope
from ecomops.rpa.rules import FieldChange, Plan

logger = logging.getLogger("ecomops.rpa")

AUDIT_COLUMNS: list[str] = ["run_id", "product_id", "field", "old_value", "new_value", "rule_id", "status", "error",
                            "screenshot", "time"]


class RpaError(RuntimeError):
    pass


@dataclass
class RunResult:
    run_id: str
    success: int
    failed: int
    audit_path: Path
    mismatches: list[str]


def _fmt(field: str, value: Any) -> str:
    if field in ("promo_price", "ad_bid"):
        return f"{float(value):.2f}"
    if field == "stock_alert":
        return str(int(value))
    return str(value)


class ConfigRpa:
    def __init__(self, headless: bool | None = None, max_attempts: int = 3) -> None:
        self.settings = get_settings()
        self.headless = headless
        self.max_attempts = max_attempts
        self.driver: Any = None

    def __enter__(self) -> "ConfigRpa":
        self.driver = make_driver(self.headless)
        self.login()
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> None:
        if self.driver:
            self.driver.quit()

    def _wait(self, timeout: float = 10) -> WebDriverWait:
        return WebDriverWait(self.driver, timeout)

    def login(self) -> None:
        s = self.settings
        if not s.admin_user or not s.admin_password:
            raise RpaError("未配置 ADMIN_USER / ADMIN_PASSWORD 环境变量")
        self.driver.get(f"{s.base_url}/admin/login")
        self.driver.find_element(By.ID, "username").send_keys(s.admin_user)
        self.driver.find_element(By.ID, "password").send_keys(s.admin_password)
        self.driver.find_element(By.ID, "login-btn").click()
        try:
            self._wait().until(EC.presence_of_element_located((By.ID, "admin-nav")))
        except TimeoutException as e:
            raise RpaError("后台登录失败") from e

    def read_configs(self) -> dict[str, dict[str, Any]]:
        """读取商品配置列表页（整页 page_source 交给 BeautifulSoup，比逐个 find_element 快得多）。"""
        self.driver.get(f"{self.settings.base_url}/admin/configs")
        self._wait().until(EC.presence_of_element_located((By.ID, "config-table")))
        soup = BeautifulSoup(self.driver.page_source, "lxml")
        configs: dict[str, dict[str, Any]] = {}
        for tr in soup.select("#config-table tbody tr"):
            cell = lambda name: tr.select_one(f"td.c-{name}").get_text(strip=True)  # noqa: E731
            pid = cell("id")
            configs[pid] = {"product_id": pid, "title": cell("title"), "category": cell("category"),
                            "status": cell("status"), "promo_price": float(cell("promo_price")),
                            "stock_alert": int(cell("stock_alert")), "ad_bid": float(cell("ad_bid"))}
        return configs

    def _submit(self, pid: str, changes: list[FieldChange]) -> None:
        self.driver.get(f"{self.settings.base_url}/admin/configs/{pid}/edit")
        self._wait().until(EC.presence_of_element_located((By.ID, "config-form")))
        for c in changes:
            el = self.driver.find_element(By.ID, c.field)
            if c.field == "status":
                Select(el).select_by_visible_text(str(c.new))
            else:
                el.clear()
                el.send_keys(_fmt(c.field, c.new))
        self.driver.find_element(By.ID, "save").click()
        toast = self._wait().until(EC.presence_of_element_located((By.CSS_SELECTOR, ".toast")))
        if "success" not in (toast.get_attribute("class") or ""):
            raise RpaError(toast.text or "保存失败")

    def _screenshot(self, run_id: str, pid: str) -> str:
        path = self.settings.log_dir / "rpa" / "screenshots" / f"{run_id}_{pid}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.driver.save_screenshot(str(path))
            return str(path)
        except WebDriverException:
            return ""

    def apply(self, plan: Plan, run_id: str | None = None) -> RunResult:
        run_id = run_id or datetime.now().strftime("%Y%m%d%H%M%S")
        audit_path = self.settings.log_dir / "rpa" / f"audit_{run_id}.csv"
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        success = failed = 0
        with open(audit_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=AUDIT_COLUMNS)
            writer.writeheader()
            for pid, changes in plan.by_product().items():
                error, shot = "", ""
                for attempt in range(1, self.max_attempts + 1):
                    try:
                        self._submit(pid, changes)
                        error = ""
                        break
                    except (RpaError, TimeoutException, WebDriverException) as e:
                        error = str(e).splitlines()[0] if str(e) else type(e).__name__
                        logger.warning("%s 第 %d 次提交失败：%s", pid, attempt, error)
                        if attempt < self.max_attempts:
                            time.sleep(0.5 * 2 ** (attempt - 1))
                if error:
                    shot = self._screenshot(run_id, pid)
                    failed += 1
                else:
                    success += 1
                rows = [{"run_id": run_id, "product_id": pid, "field": c.field, "old_value": _fmt(c.field, c.old),
                         "new_value": _fmt(c.field, c.new), "rule_id": c.rule_id,
                         "status": "failed" if error else "success", "error": error, "screenshot": shot,
                         "time": datetime.now().isoformat(timespec="seconds")} for c in changes]
                writer.writerows(rows)
                f.flush()
                _log_to_db(rows)
        mismatches = self.verify(plan, audit_path)
        return RunResult(run_id, success, failed, audit_path, mismatches)

    def verify(self, plan: Plan, audit_path: Path) -> list[str]:
        """重新读取后台，核对成功项是否真正生效。"""
        ok = {(r["product_id"], r["field"]) for r in read_audit(audit_path) if r["status"] == "success"}
        actual = self.read_configs()
        return [
            f"{c.product_id}.{c.field} 期望 {_fmt(c.field, c.new)} 实际 {_fmt(c.field, actual[c.product_id][c.field])}"
            for c in plan.changes
            if (c.product_id, c.field) in ok and _fmt(c.field, actual[c.product_id][c.field]) != _fmt(c.field, c.new)
        ]


def _log_to_db(rows: list[dict[str, str]]) -> None:
    with session_scope() as s:
        for r in rows:
            s.add(ConfigChangeLog(run_id=r["run_id"], product_id=r["product_id"], field=r["field"],
                                  old_value=r["old_value"], new_value=r["new_value"], rule_id=r["rule_id"],
                                  status=r["status"], error=r["error"], created_at=datetime.now()))


def read_audit(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def rollback_plan(audit_path: Path) -> Plan:
    """把审计日志中成功的变更反向生成回滚计划。"""
    changes = [FieldChange(r["product_id"], r["field"], r["new_value"], r["old_value"], f"ROLLBACK:{r['run_id']}")
               for r in read_audit(audit_path) if r["status"] == "success"]
    return Plan(changes, [])
