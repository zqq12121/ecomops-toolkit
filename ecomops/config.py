"""统一配置：全部来自环境变量（.env 仅用于本地开发）。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    base_url: str
    database_url: str
    admin_user: str
    admin_password: str
    headless: bool
    download_delay: float
    concurrent_requests: int
    alert_missing_rate: float
    alert_webhook_url: str
    max_price_change_pct: float
    data_dir: Path
    output_dir: Path
    log_dir: Path
    user_agent: str


@lru_cache
def get_settings() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", PROJECT_ROOT / "data"))
    return Settings(
        base_url=os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
        database_url=os.getenv("DATABASE_URL") or f"sqlite:///{data_dir / 'ecomops.db'}",
        admin_user=os.getenv("ADMIN_USER", ""),
        admin_password=os.getenv("ADMIN_PASSWORD", ""),
        headless=_env_bool("HEADLESS", True),
        download_delay=float(os.getenv("DOWNLOAD_DELAY", "0.05")),
        concurrent_requests=int(os.getenv("CONCURRENT_REQUESTS", "8")),
        alert_missing_rate=float(os.getenv("ALERT_MISSING_RATE", "0.05")),
        alert_webhook_url=os.getenv("ALERT_WEBHOOK_URL", ""),
        max_price_change_pct=float(os.getenv("MAX_PRICE_CHANGE_PCT", "30")),
        data_dir=data_dir,
        output_dir=Path(os.getenv("OUTPUT_DIR", PROJECT_ROOT / "output")),
        log_dir=Path(os.getenv("LOG_DIR", PROJECT_ROOT / "logs")),
        user_agent=os.getenv("CRAWLER_USER_AGENT", "EcomOpsBot/1.0 (+https://github.com/zqq12121/ecomops-toolkit)"),
    )
