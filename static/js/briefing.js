/* 每日简报 · 时间流渲染
 * 读 briefing JSON（LLM 叙事版优先，数据兜底版降级），渲染时间轴 + 买卖建议。
 *
 * ⚠️ 股票与可转债的**买卖建议**是确定性硬数据（来自 stock_advice / cb_advice），
 * 无论 LLM 叙事版还是数据兜底版都渲染同一份 —— 买卖建议不做 LLM 生成。
 */
import { fetchBriefing, fetchBriefingDates, fetchBriefingInput } from "./api.js";

function $(id) { return document.getElementById(id); }

function fmt(v, n) { return Number(v).toFixed(n == null ? 1 : n); }
function signed(v, n) { const x = Number(v); return (x > 0 ? "+" : "") + fmt(x, n); }
function pctClass(v) { return v > 0 ? "briefing-up" : v < 0 ? "briefing-down" : "briefing-flat"; }

const WEEKDAYS = ["日", "一", "二", "三", "四", "五", "六"];

function renderTimeline(data, isFallback) {
  const host = $("briefing-timeline");
  if (!host) return;
  const nodes = data.intraday_nodes || [];
  // ETF 资金看板已下线（2026-12-06）⇒ 盘中节奏没有数据源。
  // 三者都空时**整块不渲染**，而不是留一句「暂无盘中数据」占着版面。
  const intra = isFallback ? data.intraday : null;
  if (!nodes.length && !intra) { host.innerHTML = ""; return; }

  const intraDate = data.intraday_date || data.date || "";
  const dateNote = intraDate && intraDate !== (data.date || "") ? "（数据截至 " + intraDate + "）" : "";
  let html = '<h2 class="briefing-timeline__title">当日盘中节奏' + dateNote + '</h2>';
  if (nodes.length) {
    for (const node of nodes) {
      html += `<div class="tl-node"><span class="tl-dot"></span><time class="tl-time">${node.time || ""}</time><p class="tl-text">${node.text || ""}</p></div>`;
    }
  } else if (intra) {
    const peak = intra.peak_minute || {};
    const hourly = intra.hourly_flow || [];
    if (hourly.length) {
      const first = hourly[0];
      html += `<div class="tl-node"><span class="tl-dot"></span><time class="tl-time">${first.hour.split("-")[0]}</time><p class="tl-text tl-text--fallback">开盘首小时成交 <span class="tl-data">${fmt(first.amount_yi)} 亿</span></p></div>`;
    }
    if (peak.time) {
      html += `<div class="tl-node"><span class="tl-dot"></span><time class="tl-time">${peak.time}</time><p class="tl-text tl-text--fallback">全天峰值 <span class="tl-data">${fmt(peak.amount_yi)} 亿/分钟</span></p></div>`;
    }
    html += `<div class="tl-node"><span class="tl-dot"></span><time class="tl-time">15:00</time><p class="tl-text tl-text--fallback">收盘，全日成交 <span class="tl-data">${fmt(intra.total_amount_yi)} 亿</span>，净${intra.total_netflow_yi >= 0 ? "申购" : "赎回"} <span class="tl-data">${fmt(Math.abs(intra.total_netflow_yi))} 亿</span></p></div>`;
  }
  host.innerHTML = html;
}

function renderEvents(data) {
  const host = $("briefing-events");
  if (!host) return;
  const events = data.events || data.recent_events || [];
  if (!events.length) { host.innerHTML = ""; return; }
  let html = '<h2 class="briefing-events__title">近期事件回顾</h2>';
  for (const e of events) {
    html += `<div class="event-item"><span class="event-date">${(e.date || "").slice(5)}</span><span class="event-type">${e.type || ""}</span><span class="event-detail">${e.detail || e.text || ""}</span></div>`;
  }
  host.innerHTML = html;
}

/* ---- 股票买入建议（确定性硬数据）---- */
function renderStockAdvice(data) {
  const host = $("briefing-stock");
  if (!host) return;
  const advice = data.stock_advice || {};
  const buy = advice.buy || [];
  if (!buy.length) { host.innerHTML = ""; return; }

  let html = '<h2 class="briefing-section__title">股票买入建议</h2>';
  html += '<div class="advice-table-wrap"><table class="advice-table"><thead><tr>';
  html += '<th>代码</th><th>名称</th><th>策略</th><th class="num">买入价</th><th class="num">止损价</th><th class="num">目标价</th><th class="num">盈亏比</th><th class="num">上涨空间</th>';
  html += '</tr></thead><tbody>';
  for (const s of buy) {
    html += `<tr>
      <td class="advice-code">${s.code || ""}</td>
      <td>${s.name || ""}</td>
      <td class="advice-strategy">${s.strategy || ""}</td>
      <td class="num">${fmt(s.buy, 2)}</td>
      <td class="num">${fmt(s.stop, 2)}</td>
      <td class="num">${fmt(s.target, 2)}</td>
      <td class="num">${fmt(s.rr, 2)}</td>
      <td class="num briefing-up">+${fmt(s.upside_pct, 1)}%</td>
    </tr>`;
  }
  html += '</tbody></table></div>';
  host.innerHTML = html;
}

/* ---- 可转债建议 + 卖出预警 ---- */
function renderCbAdvice(data) {
  const host = $("briefing-cb");
  if (!host) return;
  const advice = data.cb_advice || {};
  const buy = advice.buy || [];
  const alerts = advice.alerts || [];
  if (!buy.length && !alerts.length) { host.innerHTML = ""; return; }

  let html = '';
  if (buy.length) {
    html += '<h2 class="briefing-section__title">可转债建议</h2>';
    html += '<div class="advice-table-wrap"><table class="advice-table"><thead><tr>';
    html += '<th>代码</th><th>名称</th><th class="num">现价</th><th class="num">止损价</th><th class="num">止盈价</th><th class="num">评分</th><th>理由</th>';
    html += '</tr></thead><tbody>';
    for (const c of buy) {
      const note = c.risk_note ? ' <span class="cb-risk">' + c.risk_note + '</span>' : '';
      html += `<tr>
        <td class="advice-code">${c.code || ""}</td>
        <td>${c.name || ""}</td>
        <td class="num">${fmt(c.price, 2)}</td>
        <td class="num">${fmt(c.stop, 2)}</td>
        <td class="num">${fmt(c.target, 2)}</td>
        <td class="num">${fmt(c.score, 1)}</td>
        <td class="advice-reason">${c.reason || ""}${note}</td>
      </tr>`;
    }
    html += '</tbody></table></div>';
  }
  if (alerts.length) {
    html += '<h2 class="briefing-section__title">转债退出预警</h2>';
    html += '<div class="advice-table-wrap"><table class="advice-table"><thead><tr><th>代码</th><th>名称</th><th>类型</th><th>原因</th></tr></thead><tbody>';
    for (const a of alerts) {
      html += `<tr><td class="advice-code">${a.code || ""}</td><td>${a.name || ""}</td><td class="briefing-down">${a.type || ""}</td><td>${a.reason || ""}</td></tr>`;
    }
    html += '</tbody></table></div>';
  }
  host.innerHTML = html;
}

async function loadBriefing(date) {
  try {
    let data;
    try {
      data = await fetchBriefing(date);
    } catch (e) {
      data = await fetchBriefingInput();
      if (data && data.date === date) { data._fallback = true; } else { throw e; }
    }
    // 买卖建议是硬数据，永远从 briefing-input 读（LLM 叙事版只提供解读，不含建议）
    if (!data.stock_advice || !data.cb_advice) {
      try {
        const input = await fetchBriefingInput();
        if (input && input.date === date) {
          data.stock_advice = input.stock_advice || data.stock_advice;
          data.cb_advice = input.cb_advice || data.cb_advice;
        }
      } catch (e) { /* 建议数据可选，缺失时表格为空 */ }
    }
    const isFallback = data._fallback === true;
    const dateEl = $("briefingDate");
    const verEl = $("briefingVersion");
    if (dateEl) {
      const d = new Date(date + "T00:00:00");
      dateEl.textContent = date + "（周" + WEEKDAYS[d.getDay()] + "）";
    }
    if (verEl) {
      verEl.textContent = isFallback ? "数据版" : "LLM 叙事版";
      verEl.className = "briefing-chip" + (isFallback ? "" : " briefing-chip--ok");
    }
    renderTimeline(data, isFallback);
    renderEvents(data);
    renderStockAdvice(data);
    renderCbAdvice(data);
  } catch (err) {
    const host = $("briefing-timeline");
    if (host) host.innerHTML = '<p class="briefing-empty">该日期暂无简报数据</p>';
  }
}

async function init() {
  try {
    const datesResp = await fetchBriefingDates();
    const dates = datesResp.dates || [];
    if (dates.length) {
      await loadBriefing(dates[0]);
    } else {
      const input = await fetchBriefingInput();
      if (input && input.date) {
        input._fallback = true;
        const dateEl = $("briefingDate");
        if (dateEl) dateEl.textContent = input.date;
        const verEl = $("briefingVersion");
        if (verEl) { verEl.textContent = "数据版"; verEl.className = "briefing-chip"; }
        renderTimeline(input, true);
        renderEvents(input);
        renderStockAdvice(input);
        renderCbAdvice(input);
      } else {
        const host = $("briefing-timeline");
        if (host) host.innerHTML = '<p class="briefing-empty">暂无简报数据，请先执行一次同步</p>';
      }
    }
  } catch (err) {
    const host = $("briefing-timeline");
    if (host) host.innerHTML = '<p class="briefing-empty">加载失败：' + (err.message || err) + '</p>';
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
