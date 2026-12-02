"""测试环境：独立的临时 SQLite / 日志目录；靶场以 TestClient 方式内嵌运行，不依赖外部服务。"""
from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator

_TMP = tempfile.mkdtemp(prefix="ecomops-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["LOG_DIR"] = f"{_TMP}/logs"
os.environ["ALERT_WEBHOOK_URL"] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from mock_site.app import MockSettings, create_app  # noqa: E402


def make_client(**kwargs: object) -> TestClient:
    settings = MockSettings(latency_ms=0, render_delay_ms=0, flaky_rate=0.0,
                            admin_user="tester", admin_password="test-only", **kwargs)  # type: ignore[arg-type]
    return TestClient(create_app(settings))


@pytest.fixture
def client_v1() -> Iterator[TestClient]:
    yield make_client(version="v1")


@pytest.fixture
def client_v2() -> Iterator[TestClient]:
    yield make_client(version="v2")
