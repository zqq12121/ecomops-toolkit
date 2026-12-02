// ==UserScript==
// @name         EcomOps 商品列表一键导出
// @namespace    ecomops-toolkit
// @version      1.0.0
// @description  在搜索结果页右下角添加“导出 CSV”按钮，把当前页商品（含广告标记、排名）导出为 Excel 可直接打开的 CSV
// @match        http://127.0.0.1:8000/*
// @match        http://localhost:8000/*
// @grant        none
// @run-at       document-idle
// ==/UserScript==

(function () {
  "use strict";

  // 与 ecomops/selectors.yaml 保持一致：每个字段一个候选列表，兼容页面改版
  const SELECTORS = {
    item: ["div.product-card", "li.goods-item"],
    fields: {
      product_id: [{ attr: "data-pid" }, { attr: "data-sku" }],
      rank: [{ attr: "data-rank" }, { attr: "data-pos" }],
      title: [{ css: "a.title" }, { css: "a.g-name" }],
      price: [{ css: "span.price" }, { css: "em.p-price" }],
      original_price: [{ css: "del.original-price" }, { css: "s.p-origin" }],
      shop: [{ css: "span.shop" }, { css: "span.g-shop" }],
      sales: [{ css: "span.sales" }, { css: "span.g-sold" }],
      is_ad: [{ css: "span.ad-tag", exists: true }, { css: "i.sponsor", exists: true }],
    },
  };

  function pick(node, specs) {
    for (const spec of specs) {
      const target = spec.css ? node.querySelector(spec.css) : node;
      if (!target) continue;
      if (spec.exists) return true;
      const value = spec.attr && spec.attr !== "text" ? target.getAttribute(spec.attr) : target.textContent.trim();
      if (value) return value;
    }
    return specs.every((s) => s.exists) ? false : "";
  }

  function parseNumber(text) {
    const m = String(text).replace(/,/g, "").match(/\d+(\.\d+)?/);
    if (!m) return "";
    let v = parseFloat(m[0]);
    if (String(text).slice(m.index + m[0].length).startsWith("万")) v *= 10000;
    return v;
  }

  function collect() {
    let nodes = [];
    for (const css of SELECTORS.item) {
      nodes = document.querySelectorAll(css);
      if (nodes.length) break;
    }
    return Array.from(nodes).map((node) => {
      const row = {};
      for (const [name, specs] of Object.entries(SELECTORS.fields)) row[name] = pick(node, specs);
      row.price = parseNumber(row.price);
      row.original_price = parseNumber(row.original_price);
      row.sales = parseNumber(row.sales);
      row.is_ad = row.is_ad ? "是" : "否";
      return row;
    });
  }

  function toCsv(rows) {
    const headers = ["排名", "商品ID", "商品名称", "价格", "原价", "店铺", "销量", "是否广告"];
    const keys = ["rank", "product_id", "title", "price", "original_price", "shop", "sales", "is_ad"];
    const esc = (v) => `"${String(v).replace(/"/g, '""')}"`;
    return [headers.join(","), ...rows.map((r) => keys.map((k) => esc(r[k])).join(","))].join("\r\n");
  }

  function download() {
    const rows = collect();
    if (!rows.length) {
      alert("当前页没有识别到商品（动态页请等加载完成后再点）");
      return;
    }
    // 加 BOM，Excel 直接打开不乱码
    const blob = new Blob(["﻿" + toCsv(rows)], { type: "text/csv;charset=utf-8" });
    const q = new URLSearchParams(location.search);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `商品列表_${q.get("q") || "首页"}_第${q.get("page") || 1}页_${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  const btn = document.createElement("button");
  btn.id = "ecomops-export-btn";
  btn.textContent = "导出 CSV";
  Object.assign(btn.style, {
    position: "fixed", right: "24px", bottom: "24px", zIndex: 9999, padding: "10px 16px",
    background: "#ff5000", color: "#fff", border: "none", borderRadius: "20px", cursor: "pointer",
    boxShadow: "0 2px 8px rgba(0,0,0,.2)", fontSize: "14px",
  });
  btn.addEventListener("click", download);
  document.body.appendChild(btn);

  // 暴露给控制台 / 自动化测试使用
  window.__ecomopsCollect = collect;
  window.__ecomopsToCsv = toCsv;
})();
