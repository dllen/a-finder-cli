/* 每日简报 · 时间流渲染
 * 读 briefing JSON（LLM 叙事版优先，数据兜底版降级），渲染时间轴 + 买卖建议。
 *
 * ⚠️ 股票与可转债的**买卖建议**是确定性硬数据（来自 stock_advice / cb_advice），
 * 无论 LLM 叙事版还是数据兜底版都渲染同一份 —— 买卖建议不做 LLM 生成。
 */
import { fetchBriefing, fetchBriefingDates, fetchBriefingInput } from "./api.js?v=577d23b0";
// ⚠️ 2026-12-23：删除自造的 escapeHtml，统一用 dom.js 的 esc。
// 原来的自造版只用在叙事/策略证据上，LLM 产物（intraday_nodes / events /
// picks / alerts）仍原样进 innerHTML ⇒ XSS。
import { $, esc } from './dom.js?v=577d23b0';

function fmt(v, n) { return Number(v).toFixed(n == null ? 1 : n); }
function signed(v, n) { const x = Number(v); return (x > 0 ? "+" : "") + fmt(x, n); }
function pctClass(v) { return v > 0 ? "briefing-up" : v < 0 ? "briefing-down" : "briefing-flat"; }

const WEEKDAYS = ["日", "一", "二", "三", "四", "五", "六"];

/* 涨跌档位标签 -> 该档中点符号（正=涨，负=跌，0=平）。
   直接由 label 的文本推不出可靠的正负（">=+3%" / "<=-3%" / "0~+1%"）， */
function bucketMid(label) {
  const l = String(label || "");
  if (l.indexOf("+3%") >= 0) return 1;
  if (l.indexOf("+1") >= 0) return 1;
  if (l.indexOf("-3%") >= 0) return -1;
  if (l.indexOf("-1") >= 0) return -1;
  if (l.indexOf("0~") >= 0) return 1;   // 0~+1% 属于上涨侧
  return 0;
}

/* ---- 市场概况（§5.2 ①）---- */
function renderOverview(data) {
  const host = $("briefing-overview");
  if (!host) return;
  const ov = data.market_overview || {};
  const summary = data.market_summary || "";
  // 数据为空 ⇒ 整块不渲染（沿用 ETF 下线时定的「不占版面」原则）
  if (!ov.trade_date && !summary) { host.innerHTML = ""; return; }

  const dist = ov.distribution || [];
  const total = dist.reduce((a, d) => a + (d.count || 0), 0);
  let html = '<h2 class="briefing-section__title">市场概况</h2>';

  if (summary) {
    html += '<p class="briefing-narrative">' + esc(summary) + '</p>';
  }

  if (total > 0) {
    html += '<div class="breadth-bar" role="img" aria-label="涨跌家数分布">';
    for (const d of dist) {
      if (!d.count) continue;
      // 按档位的中点判色，不要靠标签里的字符位置 ——
      // "<=-3%" 的 "-" 不在开头，">=+3%" 也不是涨。
      const mid = bucketMid(d.label);
      const cls = mid > 0 ? "breadth-bar__seg--up"
                : mid < 0 ? "breadth-bar__seg--down"
                : "breadth-bar__seg--flat";
      const w = (d.count / total * 100).toFixed(2);
      html += '<span class="breadth-bar__seg ' + cls + '" style="width:' + w + '%" title="' +
              esc(d.label + " " + d.count + " 家") + '"></span>';
    }
    html += "</div>";
    html += '<div class="breadth-legend">';
    html += '<span class="breadth-legend__item briefing-up">涨 ' + fmt(ov.advancing, 0) + "</span>";
    html += '<span class="breadth-legend__item briefing-flat">平 ' + fmt(ov.unchanged, 0) + "</span>";
    html += '<span class="breadth-legend__item briefing-down">跌 ' + fmt(ov.declining, 0) + "</span>";
    html += "</div>";
  }

  // 分布分档
  if (dist.length) {
    html += '<div class="briefing-dist">';
    for (const d of dist) {
      html += '<div class="briefing-dist__item">';
      html += '<span class="briefing-dist__label">' + esc(d.label) + "</span>";
      html += '<span class="briefing-dist__count">' + fmt(d.count, 0) + "</span>";
      html += "</div>";
    }
    html += "</div>";
  }

  // 量能分位
  if (ov.volume_ratio_20d != null) {
    const r = Number(ov.volume_ratio_20d);
    const word = r > 1.1 ? "放量" : r < 0.9 ? "缩量" : "量能持平";
    html += '<p class="briefing-fact">成交额较近 20 个交易日均量 <span class="briefing-data">' +
            word + "（" + fmt(r * 100, 0) + "%）</span></p>";
  }

  host.innerHTML = html;
}

/* ---- 市场状态（第二期：策略 x 市场状态分层统计）---- */
const REGIME_LABEL = { bull: "牛市", sideways: "震荡", bear: "熊市" };

function renderRegime(data) {
  const host = $("briefing-regime");
  if (!host) return;
  const mr = data.market_regime || {};
  // 数据为空 ⇒ 整块不渲染（沿用「不占版面」原则）
  if (!mr.regime) { host.innerHTML = ""; return; }

  const label = REGIME_LABEL[mr.regime] || mr.regime;
  const cls = mr.regime === "bull" ? "briefing-up"
            : mr.regime === "bear" ? "briefing-down" : "briefing-flat";
  let html = '<h2 class="briefing-section__title">市场状态</h2>';
  html += '<p class="briefing-fact">当前市场状态 <span class="briefing-data ' + cls + '">';
  html += esc(label) + "</span>";
  if (mr.confidence != null) {
    html += "（确信度 " + fmt(Number(mr.confidence) * 100, 0) + "%）";
  }
  html += "</p>";

  // 各状态下的策略表现
  const layers = mr.layers || {};
  const states = Object.keys(layers).sort();
  if (states.length) {
    html += '<div class="briefing-dist">';
    for (const reg of states) {
      const items = layers[reg] || [];
      if (!items.length) continue;
      const usable = items.filter((x) => x.usable);
      html += '<div class="briefing-dist__item">';
      html += '<span class="briefing-dist__label">' +
              esc(REGIME_LABEL[reg] || reg) + "</span>";
      html += '<span class="briefing-dist__count">' + usable.length + " 个可用</span>";
      html += "</div>";
    }
    html += "</div>";
  }

  // 当前状态下的策略明细（只列样本足够的层）
  const cur = layers[mr.regime] || [];
  const rows = cur.filter((x) => x.usable).slice(0, 8);
  if (rows.length) {
    html += '<div class="advice-table-wrap"><table class="advice-table">';
    html += "<thead><tr><th>策略</th><th class=\"num\">样本</th>" +
            "<th class=\"num\">期望</th><th class=\"num\">建议止损</th></tr></thead>";
    html += "<tbody>";
    for (const x of rows) {
      const e = x.expectancy_pct;
      const ecls = e == null ? "" : (e > 0 ? "briefing-up" : e < 0 ? "briefing-down" : "briefing-flat");
      const stop = x.implied_stop_pct == null ? "—" : fmt(x.implied_stop_pct, 2) + "%";
      html += "<tr><td>" + esc(x.strategy) + "</td>";
      html += "<td>" + fmt(x.n, 0) + "</td>";
      html += '<td class="' + ecls + '">' + (e == null ? "—" : fmt(e, 2) + "%") + "</td>";
      html += "<td>" + stop + "</td></tr>";
    }
    html += "</tbody></table></div>";
  }

  host.innerHTML = html;
}
/* ---- 选股解读（§5.2 ②）---- */
function renderInsight(data) {
  const host = $("briefing-insight");
  if (!host) return;
  const pi = data.picks_insight || {};
  const commentary = data.picks_commentary || "";
  const highlights = data.picks_highlight || [];
  if (!pi.total && !commentary && !highlights.length) { host.innerHTML = ""; return; }

  let html = "";
  if (commentary) {
    html += '<h2 class="briefing-section__title">选股解读</h2>';
    html += '<p class="briefing-narrative">' + esc(commentary) + "</p>";
  }

  // 指标条：相对表现是简报的核心
  const metrics = [];
  if (pi.beat_market_pct != null) {
    metrics.push({ label: "跑赢大盘", value: fmt(pi.beat_market_pct, 0) + "%",
                   cls: pi.beat_market_pct >= 50 ? "briefing-up" : "briefing-down" });
  }
  if (pi.avg_day_pct_vs_market != null) {
    const v = Number(pi.avg_day_pct_vs_market);
    metrics.push({ label: "超额收益", value: signed(v, 2) + "%",
                   cls: v >= 0 ? "briefing-up" : "briefing-down" });
  }
  if (pi.positive_pct != null) {
    metrics.push({ label: "当日上涨", value: fmt(pi.positive_pct, 0) + "%", cls: "briefing-up" });
  }
  if (pi.priced != null && pi.total != null) {
    const extra = pi.unpriced ? "（" + fmt(pi.unpriced, 0) + " 只停牌无当日行情）" : "";
    metrics.push({ label: "有效样本", value: fmt(pi.priced, 0) + " / " + fmt(pi.total, 0) + extra,
                   cls: "briefing-flat" });
  }
  if (metrics.length) {
    html += '<div class="briefing-metrics">';
    for (const m of metrics) {
      html += '<div class="briefing-metric">';
      html += '<span class="briefing-metric__label">' + esc(m.label) + "</span>";
      html += '<span class="briefing-metric__value ' + m.cls + '">' + esc(m.value) + "</span>";
      html += "</div>";
    }
    html += "</div>";
  }

  // ---- 策略证据（凯利口径）----
  // 这是 strategy_mix 首次被渲染：它原本只进 prompt，读者一直看不见。
  // ⚠️ 不放 f*：当前 b/l 只有 2.5%-10.5%，凯利给的理论仓位会到 1756%，
  // 印出来一定会被误读成「满仓」。见 spec §4.1。
  const mix = pi.strategy_mix || [];
  if (mix.length) {
    html += '<h2 class="briefing-section__title">策略证据</h2>';
    html += '<div class="advice-table-wrap"><table class="advice-table"><thead><tr>';
    html += '<th>策略</th><th class="num">只数</th><th class="num">历史胜率</th>';
    html += '<th class="num">期望</th><th>稳定性</th><th class="num">建议止损</th>';
    html += '</tr></thead><tbody>';
    let pass = 0;
    for (const m of mix) {
      const e = m.expectancy_pct;
      const eText = e == null ? "—" : signed(e, 2) + "%";
      const eCls = e == null ? "briefing-flat" : pctClass(e);
      // 样本不足必须标出来：实测 RSI超卖是唯一「稳定」且期望最高的行，
      // 但它 n=83 < 150，不标注会被误读成最优。
      const thin = m.enough_samples === false
        ? ' <span class="briefing-muted">样本少</span>' : "";
      const stop = m.implied_stop_pct;
      const stopText = stop == null ? "—" : fmt(stop, 2) + "%";
      // 只显示破折号会被当成「缺数据」，必须解释它的含义。
      const stopAttr = stop == null
        ? ' title="负期望，按凯利口径不宜开仓"' : "";
      const stableText = m.stable ? "稳定" : "不稳定";
      if (e != null && e > 0 && m.stable === true && m.enough_samples === true) pass++;
      html += "<tr>";
      html += "<td>" + esc(m.strategy || "") + "</td>";
      html += '<td class="num">' + fmt(m.count, 0) + "</td>";
      html += '<td class="num">' +
              (m.hist_win_rate == null ? "—" : fmt(m.hist_win_rate, 1) + "%") + "</td>";
      html += '<td class="num ' + eCls + '">' + eText + thin + "</td>";
      html += "<td>" + esc(stableText) + "</td>";
      html += '<td class="num"' + stopAttr + ">" + stopText + "</td>";
      html += "</tr>";
    }
    html += "</tbody></table></div>";
    html += '<p class="briefing-fact">今日 ' + fmt(mix.length, 0) + " 个策略中 " +
            fmt(pass, 0) + " 个同时满足 <strong>正期望 ∧ 稳定 ∧ 样本充足</strong></p>";
  }

  // 今日亮点（启用早已写好但从未使用的 .pick-card 样式）
  if (highlights.length) {
    html += '<h2 class="briefing-section__title">今日亮点</h2>';
    html += '<div class="briefing-picks"><div class="pick-cards">';
    for (const p of highlights) {
      const pct = p.day_pct;
      const pctText = pct == null ? "无" : signed(pct, 2) + "%";
      const pctCls = pct == null ? "briefing-flat" : pct > 0 ? "briefing-up" : "briefing-down";
      html += '<div class="pick-card">';
      html += '<div class="pick-card__name">' + esc(p.name || "") + "</div>";
      html += '<div class="pick-card__code">' + esc(p.code || "") +
              (p.strategy ? " · " + esc(p.strategy) : "") + "</div>";
      html += '<div class="pick-card__pct ' + pctCls + '">' + esc(pctText) + "</div>";
      if (p.reason) {
        html += '<div class="pick-card__strategy">' + esc(p.reason) + "</div>";
      }
      html += "</div>";
    }
    html += "</div></div>";
  }

  host.innerHTML = html;
}

function renderTimeline(data, isFallback) {
  const host = $("briefing-timeline");
  if (!host) return;
  const nodes = data.intraday_nodes || [];
  // ETF 资金看板已下线（2026-12-06）⇒ 盘中节奏没有数据源。
  // 三者都空时**整块不渲染**，而不是留一句「暂无盘中数据」占着版面。
  const intra = isFallback ? data.intraday : null;
  if (!nodes.length && !intra) { host.innerHTML = ""; return; }

  const intraDate = data.intraday_date || data.date || "";
  const dateNote = intraDate && intraDate !== (data.date || "") ? "（数据截至 " + esc(intraDate) + "）" : "";
  let html = '<h2 class="briefing-timeline__title">当日盘中节奏' + dateNote + '</h2>';
  if (nodes.length) {
    for (const node of nodes) {
      html += `<div class="tl-node"><span class="tl-dot"></span><time class="tl-time">${esc(node.time || "")}</time><p class="tl-text">${esc(node.text || "")}</p></div>`;
    }
  } else if (intra) {
    const peak = intra.peak_minute || {};
    const hourly = intra.hourly_flow || [];
    if (hourly.length) {
      const first = hourly[0];
      html += `<div class="tl-node"><span class="tl-dot"></span><time class="tl-time">${esc(first.hour.split("-")[0])}</time><p class="tl-text tl-text--fallback">开盘首小时成交 <span class="tl-data">${fmt(first.amount_yi)} 亿</span></p></div>`;
    }
    if (peak.time) {
      html += `<div class="tl-node"><span class="tl-dot"></span><time class="tl-time">${esc(peak.time)}</time><p class="tl-text tl-text--fallback">全天峰值 <span class="tl-data">${fmt(peak.amount_yi)} 亿/分钟</span></p></div>`;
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
    html += `<div class="event-item"><span class="event-date">${esc((e.date || "").slice(5))}</span><span class="event-type">${esc(e.type || "")}</span><span class="event-detail">${esc(e.detail || e.text || "")}</span></div>`;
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
      <td class="advice-code">${esc(s.code || "")}</td>
      <td>${esc(s.name || "")}</td>
      <td class="advice-strategy">${esc(s.strategy || "")}</td>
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
      const note = c.risk_note ? ' <span class="cb-risk">' + esc(c.risk_note) + '</span>' : '';
      html += `<tr>
        <td class="advice-code">${esc(c.code || "")}</td>
        <td>${esc(c.name || "")}</td>
        <td class="num">${fmt(c.price, 2)}</td>
        <td class="num">${fmt(c.stop, 2)}</td>
        <td class="num">${fmt(c.target, 2)}</td>
        <td class="num">${fmt(c.score, 1)}</td>
        <td class="advice-reason">${esc(c.reason || "")}${note}</td>
      </tr>`;
    }
    html += '</tbody></table></div>';
  }
  if (alerts.length) {
    html += '<h2 class="briefing-section__title">转债退出预警</h2>';
    html += '<div class="advice-table-wrap"><table class="advice-table"><thead><tr><th>代码</th><th>名称</th><th>类型</th><th>原因</th></tr></thead><tbody>';
    for (const a of alerts) {
      html += `<tr><td class="advice-code">${esc(a.code || "")}</td><td>${esc(a.name || "")}</td><td class="briefing-down">${esc(a.type || "")}</td><td>${esc(a.reason || "")}</td></tr>`;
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
      // 无 LLM 叙事版 ⇒ 用该日期的确定性输入兜底（按日期归档）
      data = await fetchBriefingInput(date);
      data._fallback = true;
    }
    // 硬数据永远从 briefing-input 读（LLM 叙事版只提供解读，不含建议/状态）
    // ⚠️ market_regime 也走这条路 —— LLM 叙事版的 JSON 里没有它，
    // 不合并的话「市场状态」那块在 LLM 版页面会整个消失。
    // ⚠️ 不按 input.date 把门 —— 旧版 briefing-input.json 只有当天一份，
    // 用日期把门会让历史日期只剩「今日亮点」。现在按日期读归档
    // （briefing-input-<date>.json），归档缺失时由 api.js 在 date 相符时
    // 退回固定名文件。
    if (!data.stock_advice || !data.cb_advice || !data.market_regime
        || !data.market_overview || !data.picks_insight) {
      try {
        const input = await fetchBriefingInput(date);
        if (input) {
          data.stock_advice = input.stock_advice || data.stock_advice;
          data.cb_advice = input.cb_advice || data.cb_advice;
          data.market_regime = input.market_regime || data.market_regime;
          data.market_overview = input.market_overview || data.market_overview;
          data.picks_insight = input.picks_insight || data.picks_insight;
          data.track_record = input.track_record || data.track_record;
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
    renderOverview(data);
    renderRegime(data);
    renderInsight(data);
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
    // 日期筛选：填选项 + 切换时重新加载
    const sel = $("briefing-date");
    if (sel) {
      sel.innerHTML = "";
      (datesResp.dates || []).forEach(d => sel.appendChild(new Option(d, d)));
      if (datesResp.dates && datesResp.dates.length) sel.value = datesResp.dates[0];
      sel.addEventListener("change", () => loadBriefing(sel.value));
    }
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
        renderOverview(input);
        renderRegime(input);
        renderInsight(input);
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
    if (host) host.innerHTML = '<p class="briefing-empty">加载失败：' + esc(err.message || err) + '</p>';
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
