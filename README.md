# EcomOps Toolkit：电商运营自动化工具箱

面向电商运营场景的轻量自动化工具集：**数据采集 → 报表自动化 → RPA 批量配置 → 质量监控**。
项目自带一个**模拟电商站（靶场）**，内置限流、JS 动态渲染、接口签名、登录态、后台偶发失败、页面改版等真实场景的“坎”。
所有功能都对着靶场开发，任何人 clone 下来都能完整复现，不依赖、也不打扰任何真实平台。

## 功能与岗位职责对照

| 模块 | 能力 | 关键技术 |
|---|---|---|
| ① 数据采集 | 商品价格、搜索排名、广告位定向采集，结构化入库；价格只在变化时写入历史（增量） | Scrapy · BeautifulSoup · Selenium · SQLAlchemy（SQLite / MySQL） |
| ② 报表自动化 | 自动登录运营后台 → 并发批量下载报表 → 清洗（GBK/UTF-8、混合日期/金额格式、去重、异常隔离）→ 生成 Excel 报表 + Word 周报 | Selenium → requests 登录态迁移 · pandas · openpyxl · python-docx |
| ③ RPA 批量配置 | Excel 规则表驱动批量修改后台配置；dry-run 预览、改价护栏、失败重试 + 截图、审计日志、一键回滚、执行后一致性校验 | Selenium · 规则引擎 |
| ④ 效率优化 | 三种采集方案基准对比，单任务耗时降低 **88%**（目标 30%+） | 抓包直连接口 · 并发翻页 · 性能基准 |
| ⑤ 反爬与接口变更 | 遇 429 自适应降速；选择器配置化 + 多候选兜底；页面改版自动告警（可推 Webhook） | Scrapy 中间件 · YAML 配置 · 质量监控 |
| ⑥ 浏览器插件 | 油猴脚本：搜索页一键导出商品 CSV（兼容改版） | JavaScript |
| ⑦ 技术文档 | 使用说明、开发日志、数据采集报告、性能对比报告 | Markdown |

## 架构

```mermaid
flowchart LR
    subgraph 靶场 mock_site
        FE[前台搜索页/首页<br/>SSR + JS 动态页]
        API[搜索接口<br/>token 签名]
        ADMIN[运营后台<br/>登录/报表/配置]
    end
    subgraph 工具箱 ecomops
        C[collect<br/>Scrapy / Selenium]
        X[extract + selectors.yaml<br/>配置化解析]
        M[monitor<br/>质量告警]
        R[reports<br/>下载/清洗/生成]
        P[rpa<br/>规则引擎/执行器]
    end
    FE & API --> C --> X --> DB[(SQLite / MySQL)]
    X --> M --> AL[alerts.jsonl / Webhook]
    ADMIN --> R --> OUT[Excel / Word]
    P <--> ADMIN
    DB --> REP[数据采集报告.md]
```

## 快速开始

```bash
make install            # 创建 .venv 并安装依赖（Python 3.11）
make env                # 生成本地 .env（后台账号密码为随机值）
make mock               # 终端 1：启动靶场 http://127.0.0.1:8000
```

```bash
make crawl-all          # 终端 2：四种采集方式各跑一遍
make report             # 报表一条龙 → output/运营报表_*.xlsx、运营周报_*.docx
make rpa-plan           # RPA dry-run：生成示例规则表并输出变更计划
make bench              # 性能基准 → docs/性能对比报告.md
make collect-report     # 数据采集报告 → docs/数据采集报告.md
make test               # 32 个单元/集成测试
```

Selenium 需要本机安装 Chrome，驱动由 Selenium Manager 自动匹配。

切换到 MySQL：先执行 `docker compose up -d mysql`，再在 `.env` 里设置 `DATABASE_URL=mysql+pymysql://ecomops:<MYSQL_PASSWORD>@127.0.0.1:3307/ecomops?charset=utf8mb4`。

## 效果数据

**采集链路优化**（6 个关键词 × 6 页，共 720 条，每个方案跑 3 次取中位数，详见 [性能对比报告](docs/性能对比报告.md)）

| 方案 | 耗时 | 相对基线 |
|---|---|---|
| A. Selenium 渲染动态页（基线） | 23.72s | — |
| B. Scrapy 解析服务端 HTML | 2.80s | **-88.2%** |
| C. Scrapy 直连 JSON 接口 | 2.89s | **-87.8%** |

**报表自动化**：7 天 × 2 类共 14 份报表，从登录、下载、清洗到生成 Excel + Word，全程约 1.5 秒（下载文件已存在时跳过）。清洗时自动去除重复行，并把异常行（负销量、缺金额、日期无法解析）隔离到「异常数据」页，不静默丢弃。

**RPA**：90 个商品、121 项变更全部成功。后台随机返回“系统繁忙”时，全部靠自动重试补上；回滚后重新生成的计划与原计划一致，说明状态完全恢复。

**改版演练**：用 `make mock-v2` 启动改版后的站点（class 名、接口字段、JSON 结构全部改变），采集结果条数不变；同时产生 `SELECTOR_FALLBACK` 告警，提示更新 `selectors.yaml`。

## 目录结构

```
mock_site/            靶场（FastAPI）：data.py 确定性假数据，app.py 前台/接口/后台
ecomops/
  collect/            spiders.py（4 个 Scrapy 爬虫）、scrapy_ext.py（429 降速中间件 + 质量/入库管道）、selenium_crawler.py
  reports/            downloader.py（登录+并发下载）、cleaner.py、generator.py、pipeline.py、collect_report.py
  rpa/                rules.py（规则引擎，纯逻辑）、runner.py（Selenium 执行器、审计、回滚）
  extract.py          配置化解析（parsel / BeautifulSoup / JSON 通用）
  selectors.yaml      选择器配置（多候选兜底）
  parsing.py          价格/销量等字段标准化
  storage.py db.py    入库与数据模型
  monitor.py          质量监控与告警
  bench.py cli.py     性能基准、命令行
userscript/           油猴插件
tests/                pytest
docs/                 使用说明、开发日志、数据采集报告、性能对比报告
```

## 合规说明

- 本项目的所有采集与 RPA 操作都只针对本地靶场。`books` 爬虫访问的 books.toscrape.com 是专供爬虫练习的公开站点，限速为 1 次/秒。
- 爬虫遵守 robots.txt，用固定 User-Agent 表明身份；应对限流的方式是**降速**，不换代理、不伪造身份、不破解验证码。
- 所有账号密码都走环境变量，仓库里不包含任何凭据。

## 文档

- [使用说明](docs/使用说明.md)
- [开发日志](docs/开发日志.md)
- [数据采集报告](docs/数据采集报告.md)（自动生成）
- [性能对比报告](docs/性能对比报告.md)（自动生成）
