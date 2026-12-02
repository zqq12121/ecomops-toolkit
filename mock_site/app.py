"""模拟电商站（靶场）：前台商品页 + 动态渲染页 + 签名 API + 运营后台。

只用于本地开发与演示采集 / RPA 工具，不对外提供服务。
内置的"坎"：限流(429)、User-Agent 校验、JS 动态渲染、接口 token、登录态 + CSRF、
后台偶发失败(503)、页面改版(MOCK_SITE_VERSION=v2 时 class 名和接口字段全变)。
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import random
import secrets
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from html import escape
from typing import Any
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from mock_site import data

STATUSES = ("上架", "下架")


@dataclass
class MockSettings:
    version: str = "v1"
    rate_limit_per_sec: int = 25
    latency_ms: int = 80
    render_delay_ms: int = 300
    price_tick_seconds: int = 300
    flaky_rate: float = 0.05
    admin_user: str = ""
    admin_password: str = ""
    token_secret: str = field(default_factory=lambda: secrets.token_hex(16))

    @classmethod
    def from_env(cls) -> "MockSettings":
        load_dotenv()
        return cls(
            version=os.getenv("MOCK_SITE_VERSION", "v1"),
            rate_limit_per_sec=int(os.getenv("MOCK_RATE_LIMIT_PER_SEC", "25")),
            latency_ms=int(os.getenv("MOCK_LATENCY_MS", "80")),
            render_delay_ms=int(os.getenv("MOCK_RENDER_DELAY_MS", "300")),
            price_tick_seconds=int(os.getenv("MOCK_PRICE_TICK_SECONDS", "300")),
            flaky_rate=float(os.getenv("MOCK_FLAKY_RATE", "0.05")),
            admin_user=os.getenv("MOCK_ADMIN_USER", ""),
            admin_password=os.getenv("MOCK_ADMIN_PASSWORD", ""),
            token_secret=os.getenv("MOCK_TOKEN_SECRET") or secrets.token_hex(16),
        )


CSS = """
body{font-family:-apple-system,"PingFang SC",sans-serif;margin:0;background:#f5f5f5;color:#222}
header{background:#ff5000;color:#fff;padding:12px 24px}header a{color:#fff;margin-right:16px}
main{max-width:1100px;margin:16px auto;padding:0 16px}
.product-list,.goods-list{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;padding:0;list-style:none}
.product-card,.goods-item,.ad-slot,.banner-item{background:#fff;padding:12px;border-radius:8px;display:flex;flex-direction:column;gap:4px}
.price,.p-price,.ad-price,.b-price{color:#ff5000;font-weight:600}
.ad-tag,.sponsor{background:#999;color:#fff;font-size:12px;padding:0 4px;width:fit-content;font-style:normal}
table{border-collapse:collapse;background:#fff;width:100%}td,th{border:1px solid #ddd;padding:6px;font-size:13px}
.toast{padding:8px 12px;border-radius:6px;margin:8px 0}.toast.success{background:#e6f7e6}.toast.error{background:#fdecea}
form label{display:block;margin:8px 0}
"""

SEARCH_JS = """
const V = "__VERSION__", RENDER_DELAY = __DELAY__;
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function card(it) {
  if (V === "v1") return `<div class="product-card" data-pid="${it.id}" data-rank="${it.rank}">${it.is_ad ? '<span class="ad-tag">广告</span>' : ''}<a class="title" href="/item/${it.id}">${esc(it.title)}</a><span class="price">¥${it.price.toFixed(2)}</span><del class="original-price">¥${it.original_price.toFixed(2)}</del><span class="shop">${esc(it.shop)}</span><span class="sales">${esc(it.sales_text)}</span></div>`;
  return `<li class="goods-item" data-sku="${it.sku}" data-pos="${it.pos}">${it.sponsored ? '<i class="sponsor">推广</i>' : ''}<a class="g-name" href="/item/${it.sku}">${esc(it.name)}</a><em class="p-price">${it.sale_price.toFixed(2)}</em><s class="p-origin">${it.list_price.toFixed(2)}</s><span class="g-shop">${esc(it.shop_name)}</span><span class="g-sold">${esc(it.sold)}</span></li>`;
}
async function main() {
  const params = new URLSearchParams(location.search);
  const q = params.get("q") || "", page = parseInt(params.get("page") || "1", 10);
  const t = await (await fetch("/api/token")).json();
  const r = await fetch(`/api/search?q=${encodeURIComponent(q)}&page=${page}`, {headers: {"X-Token": t.token}});
  const d = await r.json();
  const list = V === "v1" ? d.items : d.data.list;
  const pages = V === "v1" ? d.total_pages : d.data.pages;
  await new Promise(res => setTimeout(res, RENDER_DELAY));
  const app = document.getElementById("app");
  if (!list.length) { app.innerHTML = '<div class="empty">没有找到相关商品</div>'; return; }
  const next = page < pages ? `/m/search?q=${encodeURIComponent(q)}&page=${page + 1}` : null;
  const listHtml = V === "v1" ? `<div class="product-list">${list.map(card).join("")}</div>` : `<ul class="goods-list">${list.map(card).join("")}</ul>`;
  const pager = V === "v1"
    ? `<div class="pager"><span class="cur">${page}/${pages}</span>${next ? `<a class="next" href="${next}">下一页</a>` : ""}</div>`
    : `<div class="pagination">${next ? `<a class="pn-next" href="${next}">下一页</a>` : ""}</div>`;
  app.innerHTML = listHtml + pager;
}
main();
"""


def layout(title: str, body: str, admin: bool = False) -> str:
    nav = ('<nav id="admin-nav"><a href="/admin">后台首页</a><a href="/admin/reports">报表中心</a>'
           '<a href="/admin/configs">商品配置</a><a href="/admin/logout">退出</a></nav>') if admin else \
          '<nav><a href="/">首页</a><a href="/search?q=手机">搜索</a><a href="/m/search?q=手机">动态页</a></nav>'
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{escape(title)}</title>'
            f'<style>{CSS}</style></head><body><header>{nav}</header><main>{body}</main></body></html>')


# ---------------- 前台渲染（v1 / v2 两套标记） ----------------

def serialize_item(it: dict[str, Any], version: str) -> dict[str, Any]:
    p: data.Product = it["product"]
    sales = data.format_sales(p.sales, version)
    if version == "v1":
        return {"id": p.id, "title": p.title, "price": it["price"], "original_price": p.original_price,
                "shop": p.shop, "sales_text": sales, "is_ad": it["is_ad"], "rank": it["rank"]}
    return {"sku": p.id, "name": p.title, "sale_price": it["price"], "list_price": p.original_price,
            "shop_name": p.shop, "sold": sales, "sponsored": it["is_ad"], "pos": it["rank"]}


def render_card(it: dict[str, Any], version: str) -> str:
    p: data.Product = it["product"]
    sales = escape(data.format_sales(p.sales, version))
    if version == "v1":
        ad = '<span class="ad-tag">广告</span>' if it["is_ad"] else ""
        return (f'<div class="product-card" data-pid="{p.id}" data-rank="{it["rank"]}">{ad}'
                f'<a class="title" href="/item/{p.id}">{escape(p.title)}</a>'
                f'<span class="price">¥{it["price"]:.2f}</span><del class="original-price">¥{p.original_price:.2f}</del>'
                f'<span class="shop">{escape(p.shop)}</span><span class="sales">{sales}</span></div>')
    ad = '<i class="sponsor">推广</i>' if it["is_ad"] else ""
    return (f'<li class="goods-item" data-sku="{p.id}" data-pos="{it["rank"]}">{ad}'
            f'<a class="g-name" href="/item/{p.id}">{escape(p.title)}</a>'
            f'<em class="p-price">{it["price"]:.2f}</em><s class="p-origin">{p.original_price:.2f}</s>'
            f'<span class="g-shop">{escape(p.shop)}</span><span class="g-sold">{sales}</span></li>')


def render_search(items: list[dict[str, Any]], q: str, page: int, total: int, version: str) -> str:
    if not items:
        return '<div class="empty">没有找到相关商品</div>'
    cards = "".join(render_card(it, version) for it in items)
    nxt = f"/search?q={quote(q)}&page={page + 1}" if page < total else ""
    if version == "v1":
        link = f'<a class="next" href="{nxt}">下一页</a>' if nxt else ""
        return (f'<div class="product-list">{cards}</div>'
                f'<div class="pager"><span class="cur">{page}/{total}</span>{link}</div>')
    link = f'<a class="pn-next" href="{nxt}">下一页</a>' if nxt else ""
    return f'<ul class="goods-list">{cards}</ul><div class="pagination">{link}</div>'


def render_home_ads(ads: list[dict[str, Any]], version: str) -> str:
    parts: list[str] = []
    for ad in ads:
        p: data.Product = ad["product"]
        if version == "v1":
            parts.append(f'<div class="ad-slot" data-slot="{ad["slot"]}" data-position="{ad["position"]}" data-pid="{p.id}">'
                         f'<a class="ad-title" href="/item/{p.id}">{escape(p.title)}</a>'
                         f'<span class="ad-price">¥{ad["price"]:.2f}</span><span class="ad-shop">{escape(p.shop)}</span></div>')
        else:
            parts.append(f'<div class="banner-item" data-name="{ad["slot"]}" data-position="{ad["position"]}" data-sku="{p.id}">'
                         f'<a class="b-name" href="/item/{p.id}">{escape(p.title)}</a>'
                         f'<em class="b-price">{ad["price"]:.2f}</em><span class="b-shop">{escape(p.shop)}</span></div>')
    return f'<section class="ads product-list">{"".join(parts)}</section>'


def create_app(settings: MockSettings | None = None) -> FastAPI:
    s = settings or MockSettings.from_env()
    app = FastAPI(title="EcomOps 模拟电商站", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = s
    app.state.configs = data.initial_configs()
    sessions: dict[str, str] = {}
    login_csrf: set[str] = set()
    hits: dict[str, deque[float]] = defaultdict(deque)

    def tick() -> int:
        return int(time.time() // s.price_tick_seconds)

    def sign(msg: str) -> str:
        return hmac.new(s.token_secret.encode(), msg.encode(), hashlib.sha256).hexdigest()[:16]

    def token_valid(token: str | None) -> bool:
        if not token or "." not in token:
            return False
        ts, sig = token.split(".", 1)
        return ts.isdigit() and hmac.compare_digest(sig, sign(ts)) and time.time() - int(ts) <= 60

    def current_user(request: Request) -> str | None:
        return sessions.get(request.cookies.get("session", ""))

    def form_csrf(request: Request) -> str:
        return sign("csrf:" + request.cookies.get("session", ""))

    def to_login(request: Request) -> RedirectResponse:
        return RedirectResponse(f"/admin/login?next={quote(request.url.path)}", status_code=303)

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        path = request.url.path
        if not request.headers.get("user-agent"):
            return PlainTextResponse("缺少 User-Agent", status_code=403)
        if not path.startswith("/admin") and path != "/robots.txt":
            ip = request.client.host if request.client else "unknown"
            now = time.monotonic()
            q = hits[ip]
            while q and now - q[0] > 1.0:
                q.popleft()
            if len(q) >= s.rate_limit_per_sec:
                return PlainTextResponse("请求过于频繁，请稍后再试", status_code=429, headers={"Retry-After": "1"})
            q.append(now)
        if s.latency_ms:
            await asyncio.sleep(s.latency_ms / 1000)
        return await call_next(request)

    # ---------------- 前台 ----------------

    @app.get("/robots.txt", response_class=PlainTextResponse)
    def robots() -> str:
        return "User-agent: *\nDisallow: /admin/\nAllow: /\n"

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        search_box = '<form action="/search"><input name="q" placeholder="搜索商品"><button>搜索</button></form>'
        return layout("首页", search_box + "<h2>推荐位</h2>" + render_home_ads(data.home_ads(tick()), s.version))

    @app.get("/search", response_class=HTMLResponse)
    def search_page(q: str = "", page: int = 1) -> str:
        items, total = data.search(q, page, tick())
        return layout(f"{q} - 搜索", f"<h2>“{escape(q)}”的搜索结果</h2>" + render_search(items, q, page, total, s.version))

    @app.get("/m/search", response_class=HTMLResponse)
    def search_dynamic(q: str = "") -> str:
        js = SEARCH_JS.replace("__VERSION__", s.version).replace("__DELAY__", str(s.render_delay_ms))
        return layout(f"{q} - 搜索", f'<div id="app">加载中...</div><script>{js}</script>')

    @app.get("/item/{pid}", response_class=HTMLResponse)
    def item_page(pid: str) -> Response:
        p = data.BY_ID.get(pid)
        if not p:
            return HTMLResponse(layout("商品不存在", "<p>商品不存在</p>"), status_code=404)
        return HTMLResponse(layout(p.title, f'<h1 class="item-title">{escape(p.title)}</h1>'
                                            f'<p class="price">¥{data.price_at(p, tick()):.2f}</p><p>{escape(p.shop)}</p>'))

    @app.get("/api/token")
    def api_token() -> dict[str, Any]:
        ts = str(int(time.time()))
        return {"token": f"{ts}.{sign(ts)}", "expires_in": 60}

    @app.get("/api/search")
    def api_search(request: Request, q: str = "", page: int = 1) -> JSONResponse:
        if not token_valid(request.headers.get("x-token")):
            return JSONResponse({"code": 401, "msg": "token 无效或已过期"}, status_code=401)
        items, total = data.search(q, page, tick())
        rows = [serialize_item(it, s.version) for it in items]
        if s.version == "v1":
            return JSONResponse({"page": page, "total_pages": total, "items": rows})
        return JSONResponse({"code": 0, "data": {"page": page, "pages": total, "list": rows}})

    # ---------------- 运营后台 ----------------

    @app.get("/admin/login", response_class=HTMLResponse)
    def login_page(error: str = "", next: str = "/admin") -> str:
        csrf = secrets.token_hex(8)
        login_csrf.add(csrf)
        msg = {"bad": "用户名或密码错误", "csrf": "页面已过期，请重试",
               "unset": "后台账号未配置（MOCK_ADMIN_USER / MOCK_ADMIN_PASSWORD）"}.get(error, "")
        tip = f'<div class="toast error">{msg}</div>' if msg else ""
        return layout("运营后台登录", f"""<h2>运营后台登录</h2>{tip}
<form method="post" action="/admin/login" id="login-form">
<input type="hidden" name="csrf" value="{csrf}"><input type="hidden" name="next" value="{escape(next)}">
<label>用户名 <input name="username" id="username"></label>
<label>密码 <input name="password" id="password" type="password"></label>
<button type="submit" id="login-btn">登录</button></form>""")

    @app.post("/admin/login")
    def login(username: str = Form(""), password: str = Form(""), csrf: str = Form(""),
              next: str = Form("/admin")) -> RedirectResponse:
        if csrf not in login_csrf:
            return RedirectResponse("/admin/login?error=csrf", status_code=303)
        login_csrf.discard(csrf)
        if not s.admin_user or not s.admin_password:
            return RedirectResponse("/admin/login?error=unset", status_code=303)
        ok = hmac.compare_digest(username.encode(), s.admin_user.encode()) and \
            hmac.compare_digest(password.encode(), s.admin_password.encode())
        if not ok:
            return RedirectResponse("/admin/login?error=bad", status_code=303)
        sid = secrets.token_hex(16)
        sessions[sid] = username
        resp = RedirectResponse(next if next.startswith("/admin") else "/admin", status_code=303)
        resp.set_cookie("session", sid, httponly=True)
        return resp

    @app.get("/admin/logout")
    def logout(request: Request) -> RedirectResponse:
        sessions.pop(request.cookies.get("session", ""), None)
        return RedirectResponse("/admin/login", status_code=303)

    @app.get("/admin", response_class=HTMLResponse)
    def admin_home(request: Request) -> Response:
        user = current_user(request)
        if not user:
            return to_login(request)
        return HTMLResponse(layout("运营后台", f"<h2>欢迎，{escape(user)}</h2><p>请从上方导航进入报表中心或商品配置。</p>", admin=True))

    @app.get("/admin/reports", response_class=HTMLResponse)
    def reports_page(request: Request, start: str = "", end: str = "") -> Response:
        if not current_user(request):
            return to_login(request)
        end_d = date.fromisoformat(end) if end else date.today() - timedelta(days=1)
        start_d = date.fromisoformat(start) if start else end_d - timedelta(days=6)
        if (end_d - start_d).days > 31 or start_d > end_d:
            return HTMLResponse(layout("报表中心", '<div class="toast error">日期范围需在 31 天内</div>', admin=True), 400)
        rows: list[str] = []
        d = start_d
        while d <= end_d:
            for typ, name in (("sales", "销售日报"), ("traffic", "流量日报")):
                href = f"/admin/reports/download?type={typ}&date={d.isoformat()}"
                rows.append(f'<tr><td>{d.isoformat()}</td><td>{name}</td><td><a class="report-link" '
                            f'data-type="{typ}" data-date="{d.isoformat()}" href="{href}">下载</a></td></tr>')
            d += timedelta(days=1)
        return HTMLResponse(layout("报表中心", "<h2>报表中心</h2><table id='report-table'><tr><th>日期</th>"
                                               f"<th>报表</th><th>操作</th></tr>{''.join(rows)}</table>", admin=True))

    @app.get("/admin/reports/download")
    def report_download(request: Request, type: str, date: str) -> Response:  # noqa: A002
        if not current_user(request):
            return to_login(request)
        day = _parse_day(date)
        if type not in ("sales", "traffic") or day is None:
            return PlainTextResponse("参数错误", status_code=400)
        if type == "sales":
            body, charset = data.sales_report_csv(day), "gbk"
        else:
            body, charset = data.traffic_report_csv(day), "utf-8"
        return Response(body, media_type=f"text/csv; charset={charset}",
                        headers={"Content-Disposition": f"attachment; filename={type}_{day.isoformat()}.csv"})

    @app.get("/admin/configs", response_class=HTMLResponse)
    def configs_page(request: Request) -> Response:
        if not current_user(request):
            return to_login(request)
        rows = "".join(
            f'<tr data-id="{c["product_id"]}"><td class="c-id">{c["product_id"]}</td><td class="c-title">{escape(c["title"])}</td>'
            f'<td class="c-category">{c["category"]}</td><td class="c-status">{c["status"]}</td>'
            f'<td class="c-promo_price">{c["promo_price"]:.2f}</td><td class="c-stock_alert">{c["stock_alert"]}</td>'
            f'<td class="c-ad_bid">{c["ad_bid"]:.2f}</td><td><a class="edit" href="/admin/configs/{c["product_id"]}/edit">编辑</a></td></tr>'
            for c in app.state.configs.values()
        )
        head = "<tr><th>商品ID</th><th>商品名称</th><th>类目</th><th>状态</th><th>促销价</th><th>库存预警</th><th>广告出价</th><th>操作</th></tr>"
        return HTMLResponse(layout("商品配置", f'<h2>商品配置</h2><table id="config-table"><thead>{head}</thead><tbody>{rows}</tbody></table>', admin=True))

    def edit_form(request: Request, pid: str, toast: str = "") -> str:
        c = app.state.configs[pid]
        opts = "".join(f'<option{" selected" if st == c["status"] else ""}>{st}</option>' for st in STATUSES)
        return layout(f"编辑 {pid}", f"""<h2>编辑商品配置 {pid}</h2><p class="c-title">{escape(c["title"])}</p>{toast}
<form method="post" id="config-form"><input type="hidden" name="csrf" value="{form_csrf(request)}">
<label>状态 <select name="status" id="status">{opts}</select></label>
<label>促销价 <input name="promo_price" id="promo_price" value="{c["promo_price"]:.2f}"></label>
<label>库存预警 <input name="stock_alert" id="stock_alert" value="{c["stock_alert"]}"></label>
<label>广告出价 <input name="ad_bid" id="ad_bid" value="{c["ad_bid"]:.2f}"></label>
<button type="submit" id="save">保存</button></form>""", admin=True)

    @app.get("/admin/configs/{pid}/edit", response_class=HTMLResponse)
    def edit_page(request: Request, pid: str, saved: int = 0) -> Response:
        if not current_user(request):
            return to_login(request)
        if pid not in app.state.configs:
            return HTMLResponse(layout("不存在", '<div class="toast error">商品不存在</div>', admin=True), 404)
        toast = '<div class="toast success">保存成功</div>' if saved else ""
        return HTMLResponse(edit_form(request, pid, toast))

    @app.post("/admin/configs/{pid}/edit")
    def edit_save(request: Request, pid: str, status: str = Form(""), promo_price: str = Form(""),
                  stock_alert: str = Form(""), ad_bid: str = Form(""), csrf: str = Form("")) -> Response:
        if not current_user(request):
            return to_login(request)
        if pid not in app.state.configs:
            return HTMLResponse(layout("不存在", '<div class="toast error">商品不存在</div>', admin=True), 404)
        if not hmac.compare_digest(csrf, form_csrf(request)):
            return HTMLResponse(edit_form(request, pid, '<div class="toast error">页面已过期，请刷新</div>'), 400)
        if random.random() < s.flaky_rate:
            return HTMLResponse(edit_form(request, pid, '<div class="toast error">系统繁忙，请稍后重试</div>'), 503)
        error = _validate_config(status, promo_price, stock_alert, ad_bid)
        if error:
            return HTMLResponse(edit_form(request, pid, f'<div class="toast error">{error}</div>'), 400)
        app.state.configs[pid].update(status=status, promo_price=round(float(promo_price), 2),
                                      stock_alert=int(stock_alert), ad_bid=round(float(ad_bid), 2))
        return RedirectResponse(f"/admin/configs/{pid}/edit?saved=1", status_code=303)

    @app.get("/admin/api/configs")
    def api_configs(request: Request) -> JSONResponse:
        if not current_user(request):
            return JSONResponse({"code": 401, "msg": "未登录"}, status_code=401)
        return JSONResponse(list(app.state.configs.values()))

    @app.post("/admin/api/reset")
    def api_reset(request: Request) -> JSONResponse:
        if not current_user(request):
            return JSONResponse({"code": 401, "msg": "未登录"}, status_code=401)
        app.state.configs = data.initial_configs()
        return JSONResponse({"code": 0})

    return app


def _parse_day(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _validate_config(status: str, promo_price: str, stock_alert: str, ad_bid: str) -> str:
    if status not in STATUSES:
        return "状态只能是 上架 / 下架"
    try:
        price, alert, bid = float(promo_price), int(stock_alert), float(ad_bid)
    except ValueError:
        return "数值格式错误"
    if price <= 0:
        return "促销价必须大于 0"
    if alert < 0:
        return "库存预警不能为负数"
    if not 0 <= bid <= 50:
        return "广告出价需在 0~50 之间"
    return ""


app = create_app()
