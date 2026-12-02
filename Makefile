PY := .venv/bin/python
KW ?= 手机,耳机,键盘,显示器

.PHONY: install env mock mock-v2 test crawl crawl-all report rpa-plan rpa-apply bench collect-report demo

install:            ## 创建虚拟环境并安装依赖
	python3.11 -m venv .venv && $(PY) -m pip install -U pip && $(PY) -m pip install -r requirements.txt

env:                ## 生成本地 .env（随机密码）
	$(PY) scripts/init_env.py

mock:               ## 启动靶场 v1（http://127.0.0.1:8000）
	$(PY) -m uvicorn mock_site.app:app --port 8000

mock-v2:            ## 启动“改版后”的靶场，验证选择器兜底与告警
	MOCK_SITE_VERSION=v2 $(PY) -m uvicorn mock_site.app:app --port 8000

test:
	$(PY) -m pytest -q

crawl:              ## 接口方式采集搜索结果
	$(PY) -m ecomops crawl search_api --keywords $(KW)

crawl-all:          ## 全部采集方式各跑一遍
	$(PY) -m ecomops crawl home_ads
	$(PY) -m ecomops crawl search_html --keywords $(KW)
	$(PY) -m ecomops crawl search_api --keywords $(KW)
	$(PY) -m ecomops crawl selenium --keywords $(KW)

report:             ## 报表：登录 → 下载 → 清洗 → Excel/Word
	$(PY) -m ecomops report run

rpa-plan:           ## RPA dry-run：只生成变更计划
	$(PY) -m ecomops rpa template
	$(PY) -m ecomops rpa plan --rules examples/rules_example.xlsx

rpa-apply:
	$(PY) -m ecomops rpa apply --rules examples/rules_example.xlsx

bench:              ## 三种采集方案性能对比 → docs/性能对比报告.md
	$(PY) -m ecomops bench

collect-report:     ## 数据采集报告 → docs/数据采集报告.md
	$(PY) -m ecomops report collect

demo: crawl-all report rpa-plan collect-report
