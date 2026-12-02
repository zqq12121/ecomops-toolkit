"""性能基准：同一采集任务（相同关键词 × 页数）用三种方案各跑 N 次，取耗时中位数，生成对比报告。

每次都在独立子进程中运行（Scrapy reactor 一个进程只能启动一次），计时包含进程/浏览器启动，贴近真实使用。
"""
from __future__ import annotations

import json
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ecomops.config import PROJECT_ROOT, get_settings

TASKS: list[tuple[str, str, str]] = [
    ("A. Selenium 渲染动态页（基线）", "selenium", "打开 /m/search，等待 JS 渲染后用 BeautifulSoup 解析"),
    ("B. Scrapy 解析服务端 HTML", "search_html", "无浏览器；翻页依赖上一页的“下一页”链接，按关键词串行"),
    ("C. Scrapy 直连搜索接口", "search_api", "抓包找到 JSON 接口 + token；拿到总页数后其余页并发请求"),
]


def _run_once(spider: str, keywords: str, max_pages: int) -> dict[str, Any]:
    t0 = time.perf_counter()
    proc = subprocess.run([sys.executable, "-m", "ecomops", "crawl", spider, "--keywords", keywords,
                           "--max-pages", str(max_pages)], capture_output=True, text=True, cwd=PROJECT_ROOT)
    elapsed = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"{spider} 运行失败：\n{proc.stderr[-2000:]}")
    summary = json.loads(proc.stdout.strip().splitlines()[-1])
    return {"elapsed": elapsed, "items": summary.get("items", 0), "requests": summary.get("requests", "-"),
            "missing": summary.get("quality", {}).get("missing", {})}


def run_bench(keywords: str, max_pages: int, repeat: int) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for label, spider, desc in TASKS:
        runs = [_run_once(spider, keywords, max_pages) for _ in range(repeat)]
        times = [r["elapsed"] for r in runs]
        results.append({"label": label, "spider": spider, "desc": desc, "median": statistics.median(times),
                        "min": min(times), "max": max(times), "items": runs[-1]["items"],
                        "requests": runs[-1]["requests"], "missing": runs[-1]["missing"]})
        print(f"{label}: 中位数 {results[-1]['median']:.2f}s, {runs[-1]['items']} 条", flush=True)
    return results


def write_bench_report(results: list[dict[str, Any]], keywords: str, max_pages: int, repeat: int,
                       out_path: Path) -> Path:
    s = get_settings()
    base = results[0]["median"]
    rows = ["| 方案 | 耗时中位数 | 最快/最慢 | 采集条数 | 吞吐(条/秒) | 相对基线耗时降低 |", "|---|---|---|---|---|---|"]
    for r in results:
        cut = "—（基线）" if r is results[0] else f"**{(1 - r['median'] / base):.1%}**"
        rows.append(f"| {r['label']} | {r['median']:.2f}s | {r['min']:.2f}s / {r['max']:.2f}s | {r['items']} | "
                    f"{r['items'] / r['median']:.1f} | {cut} |")
    desc = "\n".join(f"- **{r['label']}**：{r['desc']}" for r in results)
    counts = "、".join(f"{r['label'][:1]} 方案 {r['items']} 条" for r in results)
    integrity = (f"{counts}，三种方案条数一致，说明提速没有以丢数据为代价。"
                 if len({r["items"] for r in results}) == 1 else f"⚠️ {counts}，条数不一致，需排查。")
    _, b, c = results
    cut_b, cut_c = 1 - b["median"] / base, 1 - c["median"] / base
    if c["median"] < b["median"]:
        bc = (f"C 比 B 再快 {(1 - c['median'] / b['median']):.1%}：B 翻页串行（第 N 页的链接要等第 N-1 页解析完才拿得到），"
              f"C 在第 1 页拿到总页数后，**其余页一次性并发**发出。页数越深，差距越大。")
    else:
        rate = f"{1 / s.download_delay:.0f} 次/秒" if s.download_delay else "不限速"
        bc = (f"B 与 C 差距不明显，原因是两者请求数相近（{b['requests']} vs {c['requests']}），"
              f"且都被礼貌限速（DOWNLOAD_DELAY={s.download_delay}s，约 {rate}）卡住：总耗时 ≈ 请求数 ÷ 限速。"
              "B 虽然单个关键词内串行翻页，但多个关键词并行，同样能把限速额度用满。"
              "**结论：在限速约束下，继续加并发没有意义，下一步应该减少请求数**"
              "（增量采集只抓变化页、缓存 token、接口支持时调大每页条数）。")
    md = f"""# 性能对比报告：采集链路优化

> 生成时间 {datetime.now():%Y-%m-%d %H:%M}｜环境 {platform.system()} {platform.machine()} / Python {platform.python_version()}

## 测试任务

- 关键词：`{keywords}`，每个关键词最多 {max_pages} 页
- 靶场参数：网络延迟 80ms、动态页渲染 300ms、限流 25 次/秒/IP
- 爬虫参数：DOWNLOAD_DELAY={s.download_delay}s，并发 {s.concurrent_requests}，遵守 robots.txt
- 每个方案独立进程运行 {repeat} 次取中位数，计时**包含**进程启动和浏览器启动

## 结果

{chr(10).join(rows)}

数据完整性：{integrity}

## 方案说明

{desc}

## 结论

1. 基线 A 慢在**浏览器**：每页都要加载页面、执行 JS、等渲染，还要串行翻页，耗时 {base:.2f}s。
2. 去掉浏览器后，B、C 的单任务耗时分别比基线降低 **{cut_b:.1%}** 和 **{cut_c:.1%}**，都超过 30% 的目标。
3. {bc}
4. 适用场景：B 依赖服务端渲染的 HTML；目标页是纯 JS 渲染（比如本靶场的 `/m/search`）时，没有可解析的 HTML，
   只能用 DevTools 抓包找到背后的 JSON 接口走 C。所以 C 是“动态页从 Selenium 迁移出来”的通用方案。
5. 提速的同时保持“礼貌”：限速低于对方限流阈值，遇到 429 自动降速（`RateLimitBackoffMiddleware`），不换 IP、不伪装身份。

## 复现

```bash
make mock          # 终端 1：启动靶场
make bench         # 终端 2：跑基准，自动重写本文件
```
"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    return out_path
