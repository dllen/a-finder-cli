// 策略研究页：四个区块。
//
// ⚠️ 纪律（来自既有 bug 教训）：
//  - 自由文本进 innerHTML 前**必须**走 dom.js 的 esc（briefing.js 漏了一半 ⇒ XSS）
//  - 不可得项渲染成「不可得 + 原因」，**不用 0 冒充**
//  - import 用**单引号**（export_json 的 ?v= 正则只匹配单引号，双引号会漏 cache-bust）

import { esc, fmt } from './dom.js';

const UNAVAILABLE = '不可得';

function el(id) { return document.getElementById(id); }

function num(v, digits = 2) {
  if (v === null || v === undefined) return UNAVAILABLE;
  const n = Number(v);
  if (!Number.isFinite(n)) return UNAVAILABLE;
  return n.toFixed(digits);
}

function pct(v, digits = 1) {
  if (v === null || v === undefined) return UNAVAILABLE;
  const n = Number(v);
  if (!Number.isFinite(n)) return UNAVAILABLE;
  return (n * 100).toFixed(digits) + '%';
}

function unavailable(reason) {
  if (!reason) return `<span class="unavailable">${UNAVAILABLE}</span>`;
  // 上游 note 有的自带「不可得：」前缀，去掉再拼，别渲染成「不可得不可得：…」
  const text = String(reason).replace(/^不可得[：:]\s*/, '');
  return `<span class="unavailable">${UNAVAILABLE}` +
    `<span class="unavailable__reason">${esc(text)}</span></span>`;
}

function stateBadge(state) {
  const cls = String(state || '').replace(/[^A-Z_]/g, '');
  return `<span class="state-badge state-badge--${cls}">${esc(state || '—')}</span>`;
}

function coverageBar(coverage, maxCoverage) {
  const pctv = Math.max(0, Math.min(100, (coverage / (maxCoverage || 1)) * 100));
  return `<div class="coverage-bar" role="img" aria-label="覆盖率 ${pctv.toFixed(1)}%">` +
    `<div class="coverage-bar__fill" style="width:${pctv.toFixed(1)}%"></div></div>`;
}

// ---------- 区块 0：元信息 ----------

function renderMeta(data) {
  const items = [
    ['评估基准日', data.as_of_date],
    ['数据截至', data.data_through],
    ['数据版本', data.dataset_version || '—'],
    ['代码版本', data.code_version || '—'],
    ['配置版本', data.config_version || '—'],
    ['基准', (data.benchmark && data.benchmark.name) || '—'],
    ['覆盖度上限', pct(data.max_possible_coverage)],
  ];
  el('research-meta').innerHTML = items.map(([k, v]) =>
    `<div class="research-meta__item"><span class="research-meta__label">${esc(k)}</span>` +
    `<span class="research-meta__value">${esc(String(v))}</span></div>`).join('');
}

function renderWarnings(data) {
  const ws = data.data_warnings || [];
  el('research-warnings').innerHTML = ws.length
    ? ws.map(w => `<div class="research-warning"><strong>${esc(w.date)}</strong> ${esc(w.issue)}</div>`).join('')
    : '';
}

// ---------- 区块 1：策略总览 ----------

function renderOverview(data) {
  const strats = data.strategies || [];
  const groups = {};
  strats.forEach(s => {
    const g = (s.score && s.score.coverage_group) || '低覆盖';
    (groups[g] = groups[g] || []).push(s);
  });
  const order = ['高覆盖', '中覆盖', '低覆盖'];
  let html = '';
  order.forEach(g => {
    const list = (groups[g] || []).slice().sort((a, b) =>
      ((a.score && a.score.rank) || 999) - ((b.score && b.score.rank) || 999));
    if (!list.length) return;
    // coverage_group 本身就带「覆盖」二字（高覆盖/中覆盖/低覆盖）
    html += `<h3 class="research-group">${esc(g)}组</h3><div class="strategy-cards">`;
    list.forEach(s => {
      const sc = s.score || {};
      const total = sc.total === null || sc.total === undefined ? UNAVAILABLE : sc.total;
      html += '<div class="strategy-card">' +
        `<div class="strategy-card__head"><span class="strategy-card__name">${esc(s.display_name)}</span>` +
        `${stateBadge(s.state)}</div>` +
        `<div class="strategy-card__family">${esc(s.family)} · 排名 ${sc.rank === undefined ? '—' : sc.rank}</div>` +
        `<div class="strategy-card__score">${esc(String(total))}<small> 分 · 覆盖 ${pct(sc.coverage)}</small></div>` +
        coverageBar(sc.coverage, data.max_possible_coverage) +
        `<div class="strategy-card__reason">${esc(s.state_reason || '')}</div>` +
        (s.caveats && s.caveats.length
          ? `<div class="strategy-card__caveat">⚠ ${esc(s.caveats.join('；'))}</div>` : '') +
        '</div>';
    });
    html += '</div>';
  });
  el('research-overview').innerHTML = html || `<div class="empty-state">${UNAVAILABLE}</div>`;
}

// ---------- 区块 2：门槛与评分 ----------

const GATE_LABEL = {
  data_quality: '数据质量与时点',
  oos_economic: '样本外有经济意义',
  no_single_dependency: '不依赖单一年份/个股',
  param_robustness: '参数扰动不翻转',
  capacity_turnover: '容量与换手可行',
  no_unexplained_anomaly: '无未解释异常',
};

const DIM_LABEL = {
  oos_risk_adjusted: '样本外风险调整后收益',
  stability: '跨年份/行业/市场状态稳定性',
  drawdown: '最大回撤与下行风险',
  calibration: '前瞻预测与概率校准',
  turnover_cost_capacity: '换手、成本与容量',
};

function gateMark(g) {
  const cls = String(g.result || '').toLowerCase();
  const sym = { pass: '✓', fail: '✗', partial: '◐', unavailable: '—' }[cls] || '—';
  const title = g.reason ? ` title="${esc(g.reason)}"` : '';
  return `<span class="gate-mark gate-mark--${cls}"${title}>${sym}</span>`;
}

function renderGates(data) {
  const strats = (data.strategies || []).slice().sort((a, b) =>
    ((a.score && a.score.rank) || 999) - ((b.score && b.score.rank) || 999));
  let html = '<div class="table-wrap"><table class="ledger"><thead><tr>' +
    '<th>策略</th><th>状态</th>' +
    Object.keys(GATE_LABEL).map(k => `<th title="${esc(GATE_LABEL[k])}">${k.slice(0, 6)}</th>`).join('') +
    '<th>总分</th><th>覆盖</th><th></th></tr></thead><tbody>';
  strats.forEach(s => {
    const sc = s.score || {};
    const gates = s.gates || [];
    html += '<tr>' +
      `<td class="name">${esc(s.display_name)}</td>` +
      `<td>${stateBadge(s.state)}</td>` +
      gates.map(g => `<td>${gateMark(g)}</td>`).join('') +
      `<td class="num">${sc.total === null || sc.total === undefined ? UNAVAILABLE : sc.total}</td>` +
      `<td class="num">${pct(sc.coverage)}</td>` +
      `<td><button type="button" class="th-sort" data-dim="${esc(s.strategy_id)}">展开</button></td></tr>`;
    // 展开行
    const dims = sc.dimensions || [];
    html += `<tr class="dim-detail" id="dim-${esc(s.strategy_id)}" hidden><td colspan="11"><table><tbody>` +
      dims.map(d => {
        const score = d.score === null || d.score === undefined
          ? unavailable(d.reason || '') : esc(String(d.score));
        const unavail = (d.unavailable_sub || []).length
          ? `<br><span class="unavailable__reason">不可得子项：${esc(d.unavailable_sub.join('、'))}` +
            (d.unavailable_reason && d.unavailable_reason[d.unavailable_sub[0]]
              ? `（${esc(d.unavailable_reason[d.unavailable_sub[0]])}）` : '') +
            (d.needs ? ` · 需要：${esc(d.needs)}` : '') + '</span>'
          : '';
        return `<tr><td>${esc(DIM_LABEL[d.id] || d.id)}（${pct(d.weight, 0)}）</td>` +
          `<td>${score}</td><td>${pct(d.coverage)}</td><td>${unavail}</td></tr>`;
      }).join('') + '</tbody></table></td></tr>';
  });
  html += '</tbody></table></div>';
  el('research-gates').innerHTML = html;
  el('research-gates').querySelectorAll('[data-dim]').forEach(btn => {
    btn.addEventListener('click', () => {
      const row = el('dim-' + btn.dataset.dim);
      if (row) row.hidden = !row.hidden;
    });
  });
}

// ---------- 区块 3：胜率与风险 ----------

function renderMetrics(data) {
  const strats = (data.strategies || []).slice().sort((a, b) =>
    ((a.score && a.score.rank) || 999) - ((b.score && b.score.rank) || 999));
  let html = '<div class="table-wrap"><table class="ledger"><thead><tr>' +
    '<th>策略</th><th>正收益率</th><th>超额胜率</th><th>组合正收益期</th>' +
    '<th>组合超额</th><th>概率校准</th><th>年化</th><th>年化超额</th>' +
    '<th>最大回撤</th><th>波动</th><th>Sharpe</th><th>Sortino</th>' +
    '<th>Calmar</th><th>换手</th><th>成本</th><th>容量</th></tr></thead><tbody>';
  strats.forEach(s => {
    const w = s.win_rates || {};
    const r = s.risk || {};
    const cal = w.probability_calibration === null || w.probability_calibration === undefined
      ? unavailable(w.calibration_note || '') : pct(w.probability_calibration);
    html += '<tr>' +
      `<td class="name">${esc(s.display_name)}</td>` +
      `<td class="num">${pct(w.stock_positive)}</td>` +
      `<td class="num">${pct(w.stock_excess)}</td>` +
      `<td class="num">${pct(w.portfolio_positive_period)}</td>` +
      `<td class="num">${pct(w.portfolio_excess)}</td>` +
      `<td class="num">${cal}</td>` +
      `<td class="num">${pct(r.annual_return)}</td>` +
      `<td class="num">${pct(r.annual_excess)}</td>` +
      `<td class="num">${pct(r.max_drawdown)}</td>` +
      `<td class="num">${pct(r.annual_vol)}</td>` +
      `<td class="num">${num(r.sharpe)}</td>` +
      `<td class="num">${num(r.sortino)}</td>` +
      `<td class="num">${num(r.calmar)}</td>` +
      `<td class="num">${pct(r.turnover)}</td>` +
      `<td class="num">${pct(r.cost)}</td>` +
      `<td class="num">${r.capacity === null || r.capacity === undefined
        ? unavailable(r.capacity_note || '') : pct(r.capacity)}</td></tr>`;
  });
  html += '</tbody></table></div>';
  el('research-metrics').innerHTML = html;
}

// ---------- 区块 4：样本外与分层 ----------

function renderOos(data) {
  const split = data.oos_split || {};
  const strats = (data.strategies || []).slice().sort((a, b) =>
    ((a.score && a.score.rank) || 999) - ((b.score && b.score.rank) || 999));
  let html = `<p class="section-note">开发期 ${esc((split.dev || {}).from || '—')} ~ ` +
    `${esc((split.dev || {}).to || '—')} ▸ 准封存期 ${esc((split.holdout || {}).from || '—')} ~ ` +
    `${esc((split.holdout || {}).to || '—')}（purge ${esc(split.embargo_days || '—')} 个交易日）</p>`;
  if (split.caveat) html += `<p class="strategy-card__caveat">⚠ ${esc(split.caveat)}</p>`;
  html += '<div class="table-wrap"><table class="ledger"><thead><tr>' +
    '<th>策略</th><th>开发期样本</th><th>准封存样本</th><th>准封存超额</th>' +
    '<th>分年份</th><th>分市场状态</th><th>行业分层</th></tr></thead><tbody>';
  strats.forEach(s => {
    const o = s.oos || {};
    const years = (o.by_year || []).map(y => `${y.year}: ${pct(y.win_rate)}`).join(' / ') || UNAVAILABLE;
    const regs = (o.by_regime || []).map(r => `${r.regime}: ${pct(r.win_rate)}`).join(' / ') || UNAVAILABLE;
    html += '<tr>' +
      `<td class="name">${esc(s.display_name)}</td>` +
      `<td class="num">${(o.dev || {}).n === undefined ? UNAVAILABLE : o.dev.n}</td>` +
      `<td class="num">${(o.holdout || {}).n === undefined ? UNAVAILABLE : o.holdout.n}</td>` +
      `<td class="num">${pct((o.holdout || {}).excess)}</td>` +
      `<td>${esc(years)}</td><td>${esc(regs)}</td>` +
      `<td>${unavailable(o.by_industry_note || '')}</td></tr>`;
  });
  html += '</tbody></table></div>';
  el('research-oos').innerHTML = html;
}

// ---------- 启动 ----------

async function main() {
  const prefix = window.DATA_PREFIX || '';
  const url = prefix + 'data/research.json';
  let data;
  try {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    data = await res.json();
  } catch (err) {
    // ⚠️ 错误必须有承接元素（cb.html 缺 #status ⇒ 错误被 dom.js 静默吞掉）
    const box = el('research-overview');
    if (box) {
      box.innerHTML = `<div class="empty-state">研究快照加载失败：${esc(String(err && err.message || err))}` +
        '<br>稍后重试，或先运行 <code>python3 scripts/generate_research.py</code>。</div>';
    }
    return;
  }
  renderMeta(data);
  renderWarnings(data);
  renderOverview(data);
  renderGates(data);
  renderMetrics(data);
  renderOos(data);
}

main();
