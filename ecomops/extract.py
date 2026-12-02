"""基于 selectors.yaml 的配置化解析：同一份配置同时支持 parsel(Scrapy) 与 BeautifulSoup。

每条记录会带上 `_fallbacks`：命中了备用选择器的字段名，用于监控"页面疑似改版"。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from bs4 import BeautifulSoup, Tag
from parsel import Selector

SELECTORS_PATH = Path(__file__).with_name("selectors.yaml")

Spec = dict[str, Any]


@lru_cache
def load_selectors(path: str = str(SELECTORS_PATH)) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


# ---------------- 单字段提取 ----------------

def _pick_parsel(node: Selector, spec: Spec) -> tuple[bool, Any]:
    css = spec.get("css")
    found = node.css(css) if css else [node]
    if not found:
        return False, None
    target = found[0]
    if spec.get("exists"):
        return True, True
    attr = spec.get("attr", "text")
    if attr == "text":
        text = "".join(target.css("::text").getall()).strip()
        return bool(text), text or None
    value = target.attrib.get(attr)
    return value is not None, value


def _pick_bs4(node: Tag, spec: Spec) -> tuple[bool, Any]:
    css = spec.get("css")
    target = node.select_one(css) if css else node
    if target is None:
        return False, None
    if spec.get("exists"):
        return True, True
    attr = spec.get("attr", "text")
    if attr == "text":
        text = target.get_text(strip=True)
        return bool(text), text or None
    value = target.get(attr)
    return value is not None, value


def _extract(node: Any, specs: list[Spec], picker: Any) -> tuple[Any, int]:
    """返回 (值, 命中的候选下标)；全部未命中时下标为 -1。"""
    for i, spec in enumerate(specs):
        ok, value = picker(node, spec)
        if ok:
            return value, i
    if all(s.get("exists") for s in specs):
        return False, -1
    return None, -1


def _extract_record(node: Any, fields: dict[str, list[Spec]], picker: Any) -> dict[str, Any]:
    record: dict[str, Any] = {}
    fallbacks: list[str] = []
    for name, specs in fields.items():
        value, idx = _extract(node, specs, picker)
        record[name] = value
        if idx > 0:
            fallbacks.append(name)
    record["_fallbacks"] = fallbacks
    return record


# ---------------- 页面级解析 ----------------

def parse_list_parsel(html: str, page_key: str) -> tuple[list[dict[str, Any]], str | None]:
    """用 parsel 解析列表页，返回 (记录列表, 下一页链接)。"""
    conf = load_selectors()[page_key]
    sel = Selector(text=html)
    nodes: list[Selector] = []
    item_idx = -1
    for i, css in enumerate(conf["item"]):
        nodes = sel.css(css)
        if nodes:
            item_idx = i
            break
    records = [_extract_record(n, conf["fields"], _pick_parsel) for n in nodes]
    if item_idx > 0:
        for r in records:
            r["_fallbacks"].append("item")
    next_url = None
    for css in conf.get("next_page", []):
        next_url = sel.css(css).attrib.get("href")
        if next_url:
            break
    return records, next_url


def parse_list_bs4(html: str, page_key: str) -> tuple[list[dict[str, Any]], str | None]:
    """用 BeautifulSoup 解析列表页（Selenium 拿到 page_source 后使用）。"""
    conf = load_selectors()[page_key]
    soup = BeautifulSoup(html, "lxml")
    nodes: list[Tag] = []
    item_idx = -1
    for i, css in enumerate(conf["item"]):
        nodes = soup.select(css)
        if nodes:
            item_idx = i
            break
    records = [_extract_record(n, conf["fields"], _pick_bs4) for n in nodes]
    if item_idx > 0:
        for r in records:
            r["_fallbacks"].append("item")
    next_url = None
    for css in conf.get("next_page", []):
        a = soup.select_one(css)
        if a and a.get("href"):
            next_url = str(a["href"])
            break
    return records, next_url


def _json_get(obj: Any, path: str) -> tuple[bool, Any]:
    cur = obj
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return False, None
        cur = cur[key]
    return True, cur


def json_first(obj: Any, paths: list[str]) -> tuple[Any, int]:
    for i, path in enumerate(paths):
        ok, value = _json_get(obj, path)
        if ok:
            return value, i
    return None, -1


def parse_api_json(payload: dict[str, Any], page_key: str = "api_search") -> tuple[list[dict[str, Any]], int]:
    """解析搜索接口 JSON，返回 (记录列表, 总页数)。"""
    conf = load_selectors()[page_key]
    items, items_idx = json_first(payload, conf["items"])
    total, _ = json_first(payload, conf["total_pages"])
    records: list[dict[str, Any]] = []
    for obj in items or []:
        record: dict[str, Any] = {}
        fallbacks = ["items"] if items_idx > 0 else []
        for name, paths in conf["fields"].items():
            value, idx = json_first(obj, paths)
            record[name] = value
            if idx > 0:
                fallbacks.append(name)
        record["_fallbacks"] = fallbacks
        records.append(record)
    return records, int(total or 0)
