"""采集质量监控：字段缺失率、备用选择器命中、空结果、限流次数 → 告警。"""
from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

import requests

from ecomops.config import get_settings
from ecomops.db import Alert, session_scope

logger = logging.getLogger("ecomops.monitor")

SEARCH_REQUIRED = ("product_id", "title", "price", "shop", "sales", "rank")


@dataclass
class AlertRecord:
    level: str
    code: str
    message: str


class QualityTracker:
    def __init__(self, required_fields: tuple[str, ...] = SEARCH_REQUIRED) -> None:
        self.required_fields = required_fields
        self.total = 0
        self.missing: Counter[str] = Counter()
        self.fallbacks: Counter[str] = Counter()

    def add(self, item: dict[str, Any]) -> None:
        self.total += 1
        for f in self.required_fields:
            if item.get(f) in (None, ""):
                self.missing[f] += 1
        self.fallbacks.update(item.get("_fallbacks", []))

    def evaluate(self, extra: dict[str, int] | None = None) -> list[AlertRecord]:
        threshold = get_settings().alert_missing_rate
        alerts: list[AlertRecord] = []
        if self.total == 0:
            alerts.append(AlertRecord("ERROR", "EMPTY_RESULT", "本次采集 0 条数据：可能是页面改版、接口变更或被限流"))
            return alerts
        for f, n in self.missing.items():
            rate = n / self.total
            if rate > threshold:
                alerts.append(AlertRecord("ERROR", "FIELD_MISSING",
                                          f"字段 {f} 缺失率 {rate:.0%}（{n}/{self.total}），超过阈值 {threshold:.0%}，疑似选择器失效"))
        if self.fallbacks:
            names = "、".join(sorted(self.fallbacks))
            alerts.append(AlertRecord("WARNING", "SELECTOR_FALLBACK",
                                      f"字段 {names} 命中了备用选择器，页面/接口疑似改版，请确认并更新 selectors.yaml 首选项"))
        if extra and extra.get("rate_limited"):
            alerts.append(AlertRecord("INFO", "RATE_LIMITED",
                                      f"触发限流 {extra['rate_limited']} 次，已自动降速重试"))
        return alerts

    def summary(self) -> dict[str, Any]:
        return {"total": self.total, "missing": dict(self.missing), "fallbacks": dict(self.fallbacks)}


def emit_alerts(alerts: list[AlertRecord], batch_id: int | None) -> None:
    """告警写库 + 写 logs/alerts.jsonl + （可选）推送 Webhook。"""
    if not alerts:
        return
    settings = get_settings()
    now = datetime.now()
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    with session_scope() as s, open(settings.log_dir / "alerts.jsonl", "a", encoding="utf-8") as f:
        for a in alerts:
            s.add(Alert(level=a.level, code=a.code, message=a.message, batch_id=batch_id, created_at=now))
            f.write(json.dumps({**asdict(a), "batch_id": batch_id, "time": now.isoformat()}, ensure_ascii=False) + "\n")
            log = logger.error if a.level == "ERROR" else logger.warning if a.level == "WARNING" else logger.info
            log("[%s] %s", a.code, a.message)
    if settings.alert_webhook_url and any(a.level != "INFO" for a in alerts):
        text = "\n".join(f"[{a.level}] {a.message}" for a in alerts)
        try:
            # 通用文本格式；企业微信/钉钉/飞书机器人需按各自格式调整 payload
            requests.post(settings.alert_webhook_url, json={"msgtype": "text", "text": {"content": text}}, timeout=5)
        except requests.RequestException as e:
            logger.warning("告警推送失败: %s", e)
