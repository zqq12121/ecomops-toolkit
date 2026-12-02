"""RPA 规则引擎：Excel 规则表 → 变更计划（纯逻辑，不碰浏览器，便于测试与 dry-run）。

规则表列：规则ID | 范围类型(全部/类目/商品ID) | 范围值 | 字段 | 操作(设置/上调%/下调%) | 值 | 备注
多条规则按顺序依次作用在"工作副本"上，同一商品同一字段以最终结果为准。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

RULE_COLUMNS: list[str] = ["规则ID", "范围类型", "范围值", "字段", "操作", "值", "备注"]
FIELDS: dict[str, str] = {"状态": "status", "促销价": "promo_price", "库存预警": "stock_alert", "广告出价": "ad_bid"}
ACTIONS: dict[str, str] = {"设置": "set", "上调%": "increase_pct", "下调%": "decrease_pct"}
SCOPES: tuple[str, ...] = ("全部", "类目", "商品ID")
STATUSES: tuple[str, ...] = ("上架", "下架")
NUMERIC_FIELDS: tuple[str, ...] = ("promo_price", "stock_alert", "ad_bid")


class RuleError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    rule_id: str
    scope_type: str
    scope_value: str
    field: str
    action: str
    value: str


@dataclass
class FieldChange:
    product_id: str
    field: str
    old: Any
    new: Any
    rule_id: str


@dataclass
class Plan:
    changes: list[FieldChange]
    rejected: list[tuple[FieldChange, str]]

    def by_product(self) -> dict[str, list[FieldChange]]:
        grouped: dict[str, list[FieldChange]] = {}
        for c in self.changes:
            grouped.setdefault(c.product_id, []).append(c)
        return grouped


def load_rules(path: Path) -> list[Rule]:
    df = pd.read_excel(path, dtype=str).fillna("")
    missing = set(RULE_COLUMNS[:6]) - set(df.columns)
    if missing:
        raise RuleError(f"规则表缺少列: {', '.join(sorted(missing))}")
    rules: list[Rule] = []
    errors: list[str] = []
    for i, row in df.iterrows():
        line = int(str(i)) + 2  # Excel 行号（含表头）
        r = {k: str(row[k]).strip() for k in RULE_COLUMNS[:6]}
        if not r["规则ID"]:
            continue
        if r["范围类型"] not in SCOPES:
            errors.append(f"第{line}行：范围类型须为 {'/'.join(SCOPES)}")
        if r["字段"] not in FIELDS:
            errors.append(f"第{line}行：字段须为 {'/'.join(FIELDS)}")
        if r["操作"] not in ACTIONS:
            errors.append(f"第{line}行：操作须为 {'/'.join(ACTIONS)}")
        field = FIELDS.get(r["字段"], "")
        action = ACTIONS.get(r["操作"], "")
        if field == "status" and (action != "set" or r["值"] not in STATUSES):
            errors.append(f"第{line}行：状态只能“设置”为 上架/下架")
        if field in NUMERIC_FIELDS:
            try:
                float(r["值"])
            except ValueError:
                errors.append(f"第{line}行：值“{r['值']}”不是数字")
        if field == "stock_alert" and action != "set":
            errors.append(f"第{line}行：库存预警只支持“设置”")
        rules.append(Rule(r["规则ID"], r["范围类型"], r["范围值"], field, action, r["值"]))
    if errors:
        raise RuleError("规则表校验失败：\n" + "\n".join(errors))
    return rules


def _targets(rule: Rule, configs: dict[str, dict[str, Any]]) -> list[str]:
    if rule.scope_type == "全部":
        return list(configs)
    values = {v.strip() for v in rule.scope_value.replace("，", ",").split(",") if v.strip()}
    key = "category" if rule.scope_type == "类目" else "product_id"
    return [pid for pid, c in configs.items() if str(c[key]) in values]


def _apply(rule: Rule, current: Any) -> Any:
    if rule.field == "status":
        return rule.value
    if rule.field == "stock_alert":
        return int(float(rule.value))
    v = float(rule.value)
    if rule.action == "set":
        new = v
    elif rule.action == "increase_pct":
        new = float(current) * (1 + v / 100)
    else:
        new = float(current) * (1 - v / 100)
    return round(new, 2)


def plan_changes(rules: list[Rule], configs: dict[str, dict[str, Any]], max_price_change_pct: float) -> Plan:
    """计算变更计划。护栏：促销价相对原值变动超过 max_price_change_pct% 的拒绝执行。"""
    working = {pid: dict(c) for pid, c in configs.items()}
    last_rule: dict[tuple[str, str], str] = {}
    for rule in rules:
        for pid in _targets(rule, working):
            working[pid][rule.field] = _apply(rule, working[pid][rule.field])
            last_rule[(pid, rule.field)] = rule.rule_id
    changes: list[FieldChange] = []
    rejected: list[tuple[FieldChange, str]] = []
    for (pid, field), rule_id in last_rule.items():
        old, new = configs[pid][field], working[pid][field]
        if old == new:
            continue
        change = FieldChange(pid, field, old, new, rule_id)
        if field == "promo_price":
            pct = abs(float(new) - float(old)) / float(old) * 100
            if pct > max_price_change_pct:
                rejected.append((change, f"改价幅度 {pct:.1f}% 超过上限 {max_price_change_pct:.0f}%"))
                continue
        if field in ("promo_price", "ad_bid") and float(new) <= 0:
            rejected.append((change, "数值必须大于 0"))
            continue
        changes.append(change)
    changes.sort(key=lambda c: (c.product_id, c.field))
    return Plan(changes, rejected)


def write_template(path: Path) -> Path:
    """生成示例规则表。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        ["R001", "类目", "耳机", "促销价", "下调%", "10", "双十二耳机类目全线 9 折"],
        ["R002", "类目", "耳机,鼠标", "广告出价", "上调%", "20", "大促期间提高出价"],
        ["R003", "商品ID", "P10001,P10002", "状态", "设置", "下架", "缺货下架"],
        ["R004", "类目", "手机", "库存预警", "设置", "80", "大促备货，提高预警线"],
        ["R005", "商品ID", "P10031", "促销价", "下调%", "50", "示例：超过改价护栏，会被拒绝"],
    ]
    pd.DataFrame(rows, columns=RULE_COLUMNS).to_excel(path, index=False)
    return path
