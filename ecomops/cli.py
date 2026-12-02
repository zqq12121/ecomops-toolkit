"""命令行入口：python -m ecomops <命令>"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ecomops.config import PROJECT_ROOT, get_settings


def _print_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, default=str))


def _confirm(msg: str, yes: bool) -> bool:
    if yes:
        return True
    return input(f"{msg} [y/N] ").strip().lower() == "y"


# ---------------- 采集 ----------------

def cmd_crawl(args: argparse.Namespace) -> int:
    if args.spider == "selenium":
        from ecomops.collect.selenium_crawler import crawl_search_selenium
        keywords = [k for k in args.keywords.split(",") if k.strip()] if args.keywords else None
        result = crawl_search_selenium(keywords, args.max_pages, headless=not args.visible)
    else:
        from ecomops.collect.runner import run_spider
        result = run_spider(args.spider, keywords=args.keywords, max_pages=args.max_pages)
    _print_json(result)
    return 0


# ---------------- 报表 ----------------

def cmd_report_run(args: argparse.Namespace) -> int:
    from ecomops.reports.pipeline import run_report_pipeline
    end = date.fromisoformat(args.end) if args.end else date.today() - timedelta(days=1)
    start = date.fromisoformat(args.start) if args.start else end - timedelta(days=6)
    result = run_report_pipeline(start, end, login_mode=args.login, force=args.force)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_report_collect(args: argparse.Namespace) -> int:
    from ecomops.reports.collect_report import build_collect_report
    print(f"已生成：{build_collect_report(Path(args.out))}")
    return 0


# ---------------- RPA ----------------

def _print_plan(plan: Any) -> None:
    from ecomops.rpa.runner import _fmt
    print(f"\n计划变更 {len(plan.changes)} 项，涉及 {len(plan.by_product())} 个商品；被护栏拒绝 {len(plan.rejected)} 项")
    for c in plan.changes[:30]:
        print(f"  [{c.rule_id}] {c.product_id}.{c.field}: {_fmt(c.field, c.old)} → {_fmt(c.field, c.new)}")
    if len(plan.changes) > 30:
        print(f"  ...（其余 {len(plan.changes) - 30} 项见计划 CSV）")
    for c, reason in plan.rejected:
        print(f"  ✗ [{c.rule_id}] {c.product_id}.{c.field}: {c.old} → {c.new}  拒绝：{reason}")


def _save_plan(plan: Any) -> Path:
    import csv
    from datetime import datetime
    path = get_settings().log_dir / "rpa" / f"plan_{datetime.now():%Y%m%d%H%M%S}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["product_id", "field", "old", "new", "rule_id", "decision"])
        w.writerows([c.product_id, c.field, c.old, c.new, c.rule_id, "执行"] for c in plan.changes)
        w.writerows([c.product_id, c.field, c.old, c.new, c.rule_id, f"拒绝：{r}"] for c, r in plan.rejected)
    return path


def cmd_rpa_template(args: argparse.Namespace) -> int:
    from ecomops.rpa.rules import write_template
    print(f"已生成示例规则表：{write_template(Path(args.out))}")
    return 0


def cmd_rpa_plan_or_apply(args: argparse.Namespace) -> int:
    from ecomops.rpa.rules import load_rules, plan_changes
    from ecomops.rpa.runner import ConfigRpa
    rules = load_rules(Path(args.rules))
    with ConfigRpa(headless=not args.visible) as rpa:
        configs = rpa.read_configs()
        plan = plan_changes(rules, configs, get_settings().max_price_change_pct)
        _print_plan(plan)
        print(f"计划已保存：{_save_plan(plan)}")
        if args.command_name == "plan" or not plan.changes:
            return 0
        if not _confirm(f"确认执行 {len(plan.changes)} 项变更？", args.yes):
            print("已取消")
            return 1
        result = rpa.apply(plan)
    print(f"\n执行完成：成功 {result.success} 个商品，失败 {result.failed} 个；审计日志 {result.audit_path}")
    print("一致性校验：" + ("全部生效 ✓" if not result.mismatches else "\n  " + "\n  ".join(result.mismatches)))
    return 0 if result.failed == 0 and not result.mismatches else 2


def cmd_rpa_rollback(args: argparse.Namespace) -> int:
    from ecomops.rpa.runner import ConfigRpa, rollback_plan
    plan = rollback_plan(Path(args.audit))
    _print_plan(plan)
    if not plan.changes or not _confirm("确认回滚以上变更？", args.yes):
        return 1
    with ConfigRpa(headless=not args.visible) as rpa:
        result = rpa.apply(plan)
    print(f"回滚完成：成功 {result.success}，失败 {result.failed}；审计日志 {result.audit_path}")
    return 0 if result.failed == 0 and not result.mismatches else 2


# ---------------- 其它 ----------------

def cmd_bench(args: argparse.Namespace) -> int:
    from ecomops.bench import run_bench, write_bench_report
    results = run_bench(args.keywords, args.max_pages, args.repeat)
    print(f"已生成：{write_bench_report(results, args.keywords, args.max_pages, args.repeat, Path(args.out))}")
    return 0


def cmd_alerts(args: argparse.Namespace) -> int:
    from sqlalchemy import select
    from ecomops.db import Alert, session_scope
    with session_scope() as s:
        for a in s.scalars(select(Alert).order_by(Alert.id.desc()).limit(args.limit)):
            print(f"{a.created_at:%m-%d %H:%M:%S} [{a.level}] {a.code} (批次 {a.batch_id}) {a.message}")
    return 0


def cmd_initdb(args: argparse.Namespace) -> int:
    from ecomops.db import get_engine
    get_engine()
    print(f"数据库已就绪：{get_settings().database_url.split('@')[-1]}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ecomops", description="电商运营自动化工具箱")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("initdb", help="建表").set_defaults(func=cmd_initdb)

    c = sub.add_parser("crawl", help="数据采集")
    c.add_argument("spider", choices=["search_html", "search_api", "home_ads", "books", "selenium"])
    c.add_argument("--keywords", default="", help="逗号分隔，默认 手机,耳机,键盘,显示器")
    c.add_argument("--max-pages", type=int, default=3)
    c.add_argument("--visible", action="store_true", help="Selenium 显示浏览器窗口")
    c.set_defaults(func=cmd_crawl)

    r = sub.add_parser("report", help="报表自动化").add_subparsers(dest="report_cmd", required=True)
    rr = r.add_parser("run", help="登录后台 → 下载 → 清洗 → 生成 Excel/Word")
    rr.add_argument("--start", help="YYYY-MM-DD，默认结束日前 6 天")
    rr.add_argument("--end", help="YYYY-MM-DD，默认昨天")
    rr.add_argument("--login", choices=["browser", "http"], default="browser")
    rr.add_argument("--force", action="store_true", help="重新下载已存在的报表")
    rr.set_defaults(func=cmd_report_run)
    rc = r.add_parser("collect", help="生成数据采集报告（Markdown）")
    rc.add_argument("--out", default=str(PROJECT_ROOT / "docs" / "数据采集报告.md"))
    rc.set_defaults(func=cmd_report_collect)

    a = sub.add_parser("rpa", help="RPA 批量修改后台配置").add_subparsers(dest="command_name", required=True)
    at = a.add_parser("template", help="生成示例规则表")
    at.add_argument("--out", default=str(PROJECT_ROOT / "examples" / "rules_example.xlsx"))
    at.set_defaults(func=cmd_rpa_template)
    for name, helptext in (("plan", "只生成变更计划（dry-run）"), ("apply", "生成计划并执行")):
        ap = a.add_parser(name, help=helptext)
        ap.add_argument("--rules", required=True)
        ap.add_argument("--yes", action="store_true", help="跳过确认")
        ap.add_argument("--visible", action="store_true")
        ap.set_defaults(func=cmd_rpa_plan_or_apply)
    ab = a.add_parser("rollback", help="按审计日志回滚")
    ab.add_argument("--audit", required=True)
    ab.add_argument("--yes", action="store_true")
    ab.add_argument("--visible", action="store_true")
    ab.set_defaults(func=cmd_rpa_rollback)

    b = sub.add_parser("bench", help="三种采集方案性能对比")
    b.add_argument("--keywords", default="手机,耳机,键盘,显示器,鼠标,充电器")
    b.add_argument("--max-pages", type=int, default=6)
    b.add_argument("--repeat", type=int, default=3)
    b.add_argument("--out", default=str(PROJECT_ROOT / "docs" / "性能对比报告.md"))
    b.set_defaults(func=cmd_bench)

    al = sub.add_parser("alerts", help="查看最近告警")
    al.add_argument("--limit", type=int, default=20)
    al.set_defaults(func=cmd_alerts)
    return p


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
                        stream=sys.stderr)
    for noisy in ("selenium", "urllib3", "scrapy", "WDM"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    args = build_parser().parse_args(argv)
    return args.func(args)
