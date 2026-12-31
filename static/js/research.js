// 策略研究页：四个区块。
//
// ⚠️ 纪律（来自既有 bug 教训）：
//  - 自由文本进 innerHTML 前**必须**走 dom.js 的 esc（briefing.js 漏了一半 ⇒ XSS）
//  - 不可得项渲染成「不可得 + 原因」，**不用 0 冒充**
//  - import 的单/双引号都行（export_json 的 ?v= 重写正则两种引号都覆盖）

import { esc } from './dom.js?v=577d23b0';

const UNAVAILABLE = '不可得';
// score.rank 是**组内**排名，跨覆盖组不可比 ⇒ 表格排序必须先按组再按 rank。
const COVERAGE_GROUPS = ['高覆盖', '中覆盖', '低覆盖'];
const COVERAGE_ORDER = { '高覆盖': 0, '中覆盖': 1, '低覆盖': 2 };

function el(id) { return document.getElementById(id); }

function unavailable(reason) {
  // 上游 note 有的自带「不可得：」前缀，去掉再拼，别渲染成「不可得不可得：…」
  const text = String(reason || '原因未记录').replace(/^不可得[：:]\s*/, '');
  return `<span class="unavailable">${UNAVAILABLE}` +
    `<span class="unavailable__reason">${esc(text)}</span></span>`;
}

function num(v, digits = 2, reason = '') {
  if (v === null || v === undefined) return unavailable(reason || '无可用数值');
  const n = Number(v);
  if (!Number.isFinite(n)) return unavailable(reason || '非数值');
  return n.toFixed(digits);
}

function pct(v, digits = 1, reason = '') {
  if (v === null || v === undefined) return unavailable(reason || '无可用数值');
  const n = Number(v);
  if (!Number.isFinite(n)) return unavailable(reason || '非数值');
  return (n * 100).toFixed(digits) + '%';
}

function stateBadge(state) {
  const cls = String(state || '').replace(/[^A-Z_]/g, '');
  return `<span class="state-badge state-badge--${cls}">${esc(state || '—')}</span>`;
}

function groupOf(s) {
  const g = s.score && s.score.coverage_group;
  return g || '低覆盖';
}

// 未知的 coverage_group（Python 端改名/加组时）排在已知组之后，不再静默归「低覆盖」
function groupOrder(s) {
  const g = groupOf(s);
  return Object.prototype.hasOwnProperty.call(COVERAGE_ORDER, g) ? COVERAGE_ORDER[g] : 99;
}

// spec §8.3 第 1 条：eligible=false 的策略不进排名。导出层已把 rank 置 null，
// 但旧产物 / 缓存里可能还带着数字 ⇒ 页面也认 gate_summary.eligible，兜一层。
function isEligible(s) {
  const g = s.gate_summary;
  return !(g && g.eligible === false);
}

function rankValue(s) {
  if (!isEligible(s)) return null;
  const r = s.score && s.score.rank;
  return (typeof r === 'number' && Number.isFinite(r)) ? r : null;
}

function rankOf(s) {
  const r = rankValue(s);
  return r === null ? 999 : r;
}

function rankText(s) {
  const r = rankValue(s);
  return r === null ? '—' : String(r);
}

// 共用 comparator：先覆盖组（高→中→低），组内再按 rank。
function compareStrategies(a, b) {
  const ga = groupOrder(a);
  const gb = groupOrder(b);
  if (ga !== gb) return ga - gb;
  return rankOf(a) - rankOf(b);
}

function isZeroCoverage(sc) {
  return sc.coverage !== null && sc.coverage !== undefined
    && Number(sc.coverage) === 0;
}

function totalReason(s) {
  const sc = s.score || {};
  if (isZeroCoverage(sc)) return '覆盖度为 0：所有评分维度都不可得';
  return '无可用评分结果';
}

function totalCell(s) {
  const sc = s.score || {};
  // coverage==0 时 total 应为 null；旧产物/上游回归可能仍给 0.0 ⇒ 以覆盖率
  // 兜底，绝不把「0 个维度可算」渲染成 0 分。
  if (isZeroCoverage(sc) || sc.total === null || sc.total === undefined) {
    return unavailable(totalReason(s));
  }
  return num(sc.total, 1, totalReason(s));
}

// n_periods==0 / 无 holdout 样本时，胜率与风险指标都没有样本。
function sampleReason(s) {
  const w = s.win_rates || {};
  if (w.n_periods === 0) return '无样本外结果（准封存期无已判定样本）';
  return '无可用数据';
}

function coverageBar(coverage, maxCoverage) {
  const cov = coverage === null || coverage === undefined ? NaN : Number(coverage);
  const ratio = Number.isFinite(cov) ? cov : 0;
  const pctv = Math.max(0, Math.min(100, (ratio / (maxCoverage || 1)) * 100));
  // aria-label 用**实际 coverage**，不是按上限归一化后的进度条宽度。
  const label = Number.isFinite(cov) ? (cov * 100).toFixed(1) + '%' : UNAVAILABLE;
  return `<div class="coverage-bar" role="img" aria-label="覆盖率 ${label}">` +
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
    `<span class="research-meta__value">${esc(v == null ? '—' : String(v))}</span></div>`).join('');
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
    const g = groupOf(s);
    (groups[g] = groups[g] || []).push(s);
  });
  let html = '';
  const groupNames = COVERAGE_GROUPS.concat(
    Object.keys(groups).filter(g => !COVERAGE_GROUPS.includes(g)).sort());
  groupNames.forEach(g => {
    const list = (groups[g] || []).slice().sort(compareStrategies);
    if (!list.length) return;
    // coverage_group 本身就带「覆盖」二字（高覆盖/中覆盖/低覆盖）
    html += `<h3 class="research-group">${esc(g)}组</h3><div class="strategy-cards">`;
    list.forEach(s => {
      const sc = s.score || {};
      const hasTotal = !isZeroCoverage(sc)
        && sc.total !== null && sc.total !== undefined;
      const suffix = hasTotal ? ' 分 · 覆盖 ' : ' · 覆盖 ';
      html += '<div class="strategy-card">' +
        `<div class="strategy-card__head"><span class="strategy-card__name">${esc(s.display_name)}</span>` +
        `${stateBadge(s.state)}</div>` +
        `<div class="strategy-card__family">${esc(s.family)} · 排名 ${esc(rankText(s))}</div>` +
        `<div class="strategy-card__score">${totalCell(s)}<small>${suffix}${pct(sc.coverage)}</small></div>` +
        coverageBar(sc.coverage, data.max_possible_coverage) +
        `<div class="strategy-card__reason">${esc(s.state_reason || '')}</div>` +
        (s.caveats && s.caveats.length
          ? `<div class="strategy-card__caveat">⚠ ${esc(s.caveats.join('；'))}</div>` : '') +
        '</div>';
    });
    html += '</div>';
  });
  el('research-overview').innerHTML = html || `<div class="empty-state">${unavailable('没有策略数据')}</div>`;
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

// 白名单映射：g.result 不被直接拼进 class / aria-label。
const GATE_RESULT = {
  PASS: { cls: 'pass', label: '通过', sym: '✓' },
  FAIL: { cls: 'fail', label: '未通过', sym: '✗' },
  PARTIAL: { cls: 'partial', label: '部分不可得', sym: '◐' },
  UNAVAILABLE: { cls: 'unavailable', label: '不可得', sym: '—' },
};

function gateMark(g) {
  const meta = GATE_RESULT[String(g.result || '').toUpperCase()] || GATE_RESULT.UNAVAILABLE;
  const title = g.reason ? `${meta.label}：${g.reason}` : meta.label;
  return `<span class="gate-mark gate-mark--${meta.cls}" role="img"` +
    ` aria-label="${esc(meta.label)}" title="${esc(title)}">` +
    `<span aria-hidden="true">${meta.sym}</span></span>`;
}

function renderGates(data) {
  const strats = (data.strategies || []).slice().sort(compareStrategies);
  let html = '<div class="table-wrap"><table class="ledger"><thead><tr>' +
    '<th>策略</th><th>状态</th>' +
    Object.keys(GATE_LABEL).map(k =>
      `<th style="white-space:normal" title="${esc(GATE_LABEL[k])}">${esc(GATE_LABEL[k])}</th>`).join('') +
    '<th>总分</th><th>覆盖</th><th></th></tr></thead><tbody>';
  strats.forEach(s => {
    const sc = s.score || {};
    const gateById = {};
    (s.gates || []).forEach(g => { if (g && g.id) gateById[g.id] = g; });
    html += '<tr>' +
      `<td class="name">${esc(s.display_name)}</td>` +
      `<td>${stateBadge(s.state)}</td>` +
      Object.keys(GATE_LABEL).map(id => {
        const g = gateById[id] || { id, result: 'UNAVAILABLE', reason: '未返回该门槛结果' };
        return `<td>${gateMark(g)}</td>`;
      }).join('') +
      `<td class="num">${totalCell(s)}</td>` +
      `<td class="num">${pct(sc.coverage)}</td>` +
      `<td><button type="button" class="th-sort" data-dim="${esc(s.strategy_id)}"` +
      ` aria-controls="dim-${esc(s.strategy_id)}" aria-expanded="false">展开</button></td></tr>`;
    // 展开行（含 spec §13.4 的 caveat：基本面策略的样本外结论必须带 caveat 标签）
    const dims = sc.dimensions || [];
    html += `<tr class="dim-detail" id="dim-${esc(s.strategy_id)}" hidden><td colspan="11"><table><tbody>` +
      dims.map(d => {
        const score = num(d.score, 1, d.reason || '该维度无可用子项');
        const unavail = (d.unavailable_sub || []).length
          ? `<br><span class="unavailable__reason">不可得子项：${esc(d.unavailable_sub.join('、'))}` +
            (d.unavailable_reason && d.unavailable_reason[d.unavailable_sub[0]]
              ? `（${esc(d.unavailable_reason[d.unavailable_sub[0]])}）` : '') +
            (d.needs ? ` · 需要：${esc(d.needs)}` : '') + '</span>'
          : '';
        return `<tr><td>${esc(DIM_LABEL[d.id] || d.id)}（${pct(d.weight, 0)}）</td>` +
          `<td>${score}</td><td>${pct(d.coverage)}</td><td>${unavail}</td></tr>`;
      }).join('') + '</tbody></table>' +
      (s.caveats && s.caveats.length
        ? `<div class="dim-detail__caveat strategy-card__caveat">⚠ ${esc(s.caveats.join('；'))}</div>`
        : '') +
      '</td></tr>';
  });
  html += '</tbody></table></div>';
  el('research-gates').innerHTML = html;
  el('research-gates').querySelectorAll('[data-dim]').forEach(btn => {
    btn.addEventListener('click', () => {
      const row = el('dim-' + btn.dataset.dim);
      if (!row) return;
      row.hidden = !row.hidden;
      btn.setAttribute('aria-expanded', String(!row.hidden));
      btn.textContent = row.hidden ? '展开' : '收起';
    });
  });
}

// ---------- 区块 3：胜率与风险 ----------

function renderMetrics(data) {
  const strats = (data.strategies || []).slice().sort(compareStrategies);
  let html = '<div class="table-wrap"><table class="ledger"><thead><tr>' +
    '<th>策略</th><th>正收益率</th><th>超额胜率</th><th>组合正收益期</th>' +
    '<th>组合超额</th><th>概率校准</th><th>年化</th><th>年化超额</th>' +
    '<th>最大回撤</th><th>波动</th><th>Sharpe</th><th>Sortino</th>' +
    '<th>Calmar</th><th>换手</th><th>成本</th><th>容量</th></tr></thead><tbody>';
  strats.forEach(s => {
    const w = s.win_rates || {};
    const r = s.risk || {};
    const reason = sampleReason(s);
    const cal = w.probability_calibration === null || w.probability_calibration === undefined
      ? unavailable(w.calibration_note || reason) : pct(w.probability_calibration);
    // spec 成本口径红线：cost 有值时也必须能看见「按当前费率回填历史」的说明
    // （以前只在 cost 为 null 时把 cost_note 当 fallback 显示 ⇒ 有值时永远看不到）。
    const costNote = r.cost_note
      ? `<div class="metric-note">${esc(r.cost_note)}</div>` : '';
    html += '<tr>' +
      `<td class="name">${esc(s.display_name)}</td>` +
      `<td class="num">${pct(w.stock_positive, 1, reason)}</td>` +
      `<td class="num">${pct(w.stock_excess, 1, reason)}</td>` +
      `<td class="num">${pct(w.portfolio_positive_period, 1, reason)}</td>` +
      `<td class="num">${pct(w.portfolio_excess, 1, reason)}</td>` +
      `<td class="num">${cal}</td>` +
      `<td class="num">${pct(r.annual_return, 1, reason)}</td>` +
      `<td class="num">${pct(r.annual_excess, 1, reason)}</td>` +
      `<td class="num">${pct(r.max_drawdown, 1, reason)}</td>` +
      `<td class="num">${pct(r.annual_vol, 1, reason)}</td>` +
      `<td class="num">${num(r.sharpe, 2, reason)}</td>` +
      `<td class="num">${num(r.sortino, 2, reason)}</td>` +
      `<td class="num">${num(r.calmar, 2, reason)}</td>` +
      `<td class="num">${pct(r.turnover, 1, reason)}</td>` +
      `<td class="num">${pct(r.cost, 1, reason)}${costNote}</td>` +
      `<td class="num">${r.capacity === null || r.capacity === undefined
        ? unavailable(r.capacity_note || reason) : pct(r.capacity)}</td></tr>`;
  });
  html += '</tbody></table></div>';
  el('research-metrics').innerHTML = html;
}

// ---------- 区块 4：样本外与分层 ----------

function renderOos(data) {
  const split = data.oos_split || {};
  const strats = (data.strategies || []).slice().sort(compareStrategies);
  let html = `<p class="section-note">开发期 ${esc((split.dev || {}).from || '—')} ~ ` +
    `${esc((split.dev || {}).to || '—')} ▸ 准封存期 ${esc((split.holdout || {}).from || '—')} ~ ` +
    `${esc((split.holdout || {}).to || '—')}（purge ${esc(split.embargo_days || '—')} 个交易日）</p>`;
  if (split.caveat) html += `<p class="strategy-card__caveat">⚠ ${esc(split.caveat)}</p>`;
  html += '<div class="table-wrap"><table class="ledger"><thead><tr>' +
    '<th>策略</th><th>开发期样本</th><th>准封存样本</th><th>准封存超额</th>' +
    '<th>分年份</th><th>分市场状态</th><th>行业分层</th></tr></thead><tbody>';
  strats.forEach(s => {
    const o = s.oos || {};
    const reason = sampleReason(s);
    const years = (o.by_year || []).map(y =>
      `${esc(y.year)}: ${pct(y.win_rate, 1, reason)}`).join(' / ');
    const regs = (o.by_regime || []).map(r =>
      `${esc(r.regime)}: ${pct(r.win_rate, 1, reason)}`).join(' / ');
    const devN = (o.dev || {}).n;
    const holdoutN = (o.holdout || {}).n;
    html += '<tr>' +
      `<td class="name">${esc(s.display_name)}</td>` +
      `<td class="num">${devN === undefined || devN === null ? unavailable('无样本计数') : esc(String(devN))}</td>` +
      `<td class="num">${holdoutN === undefined || holdoutN === null ? unavailable('无样本计数') : esc(String(holdoutN))}</td>` +
      `<td class="num">${pct((o.holdout || {}).excess, 1, reason)}</td>` +
      `<td>${years || unavailable(reason)}</td><td>${regs || unavailable(reason)}</td>` +
      `<td>${unavailable(o.by_industry_note || reason)}</td></tr>`;
  });
  html += '</tbody></table></div>';
  el('research-oos').innerHTML = html;
}

// ---------- 启动 ----------

function researchUrl() {
  // Flask 页面 URL 是 /research；相对 data/research.json 会解析成
  // /data/research.json（没有这个路由）⇒ API 模式必须走 /api/research。
  if (window.APP_MODE === 'api') return '/api/research';
  return (window.DATA_PREFIX || '') + 'data/research.json';
}

async function main() {
  const url = researchUrl();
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
