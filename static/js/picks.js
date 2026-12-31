// 每日机会页入口

import { fetchPicks, fetchDates, fetchStats, postRefresh, pollJob } from './api.js?v=577d23b0';
import { $, esc, fillDateSelect, setStatus, setProgress, setLog, showBoardLoading, whenBoardReady } from './dom.js?v=577d23b0';
import { setDateFilterState } from './date-filter.js?v=577d23b0';
import { renderPicksBoard } from './table.js?v=577d23b0';
import { startDashboard } from './dashboard.js?v=577d23b0';

const PICKS_COLS = [
  { key: 'code',     label: '代码', type: 'str',  cls: '' },
  { key: 'name',     label: '名称', type: 'str',  cls: '' },
  { key: 'strategy', label: '策略', type: 'str',  cls: '' },
  { key: 'buy',      label: '买入', type: 'num',  cls: 'num' },
  { key: 'stop',     label: '止损', type: 'num',  cls: 'num' },
  { key: 'target',   label: '目标', type: 'num',  cls: 'num' },
  // 涨跌% = 榜单交易日当天的涨跌幅；收益% = 最新收盘相对买入价。
  // 两列分开是为了解决「默认（最新）榜单上涨跌% 恒为 0.00%」：买入价就是
  // 当天收盘，自买入收益在那一天必然是 0，真正的涨跌要看 day_pct。
  { key: 'day_pct',  label: '涨跌%', type: 'num', cls: 'num' },
  { key: 'ret_pct',  label: '收益%', type: 'num', cls: 'num' },
  { key: 'score',    label: '评分', type: 'num',  cls: 'num' },
];

const state = { data: null, sort: { key: 'score', dir: -1 }, filter: '' };

// 统计面板：胜率 1 位、平均收益 2 位，和 API 的精度一致。否则同一列会出现
// 「41 / 46.8」「+1 / +1.6 / -1.35」这种像没格式化的读数（review 抓到的）。
function rate(v) { return v == null ? '无' : Number(v).toFixed(1); }
function signedRet(v) {
  if (v == null) return '无';
  const n = Number(v);
  return (n > 0 ? '+' : '') + n.toFixed(2);
}

function drawBoard() {
  const groups = (state.data && state.data.groups) || {};
  const board = $('board');
  if (!board) return;
  renderPicksBoard(board, groups, PICKS_COLS, state.sort, state.filter);
}

// 凯利稳定性徽章。three states：
//   样本不足（n < KellyConfig.min_samples）/ 稳定（前后半段 E 同号）/ 不稳定
function stabilityBadge(k) {
  if (!k) return '<span class="badge badge--muted">—</span>';
  if (!k.enough_samples) {
    return '<span class="badge badge--warn">样本不足</span>';
  }
  if (k.stable) {
    return '<span class="badge badge--ok">稳定</span>';
  }
  return '<span class="badge badge--muted">不稳定</span>';
}

function drawStats(d) {
  const el = $('stats');
  if (!el) return;
  const strategies = d.strategies || [];
  const monthly = d.monthly || [];
  if (!strategies.length && !monthly.length) {
    el.innerHTML = '<div class="empty-state">暂无历史标注样本</div>';
    return;
  }
  let html = '<div class="panels">';
  if (strategies.length) {
    html += '<section class="panel" aria-labelledby="stats-by-strategy">' +
      '<h3 class="panel__title" id="stats-by-strategy">按策略</h3>' +
      '<table class="ledger"><thead><tr><th>策略</th><th class="num">样本</th>' +
      '<th class="num">胜率%</th><th class="num">平均收益%</th>' +
      '<th class="num">f*</th><th class="num">建议止损%</th>' +
      '<th>稳定性</th></tr></thead><tbody>';
    strategies.forEach(r => {
      const cls = r.expectancy > 0 ? 'up' : (r.expectancy < 0 ? 'down' : 'flat');
      const k = r.kelly || null;
      const fStar = k ? (k.f_star >= 0 ? '+' : '') + k.f_star.toFixed(2) : '—';
      const impStop = (k && k.implied_stop !== null && k.implied_stop !== undefined)
        ? k.implied_stop.toFixed(2) : '—';
      html += `<tr><td>${esc(r.strategy)}</td><td class="num">${r.n}</td>` +
        `<td class="num">${rate(r.win_rate)}</td>` +
        `<td class="num ${cls}">${signedRet(r.expectancy)}</td>` +
        `<td class="num mono">${fStar}</td>` +
        `<td class="num mono">${impStop}</td>` +
        `<td>${stabilityBadge(k)}</td></tr>`;
    });
    html += '</tbody></table></section>';
  }
  if (monthly.length) {
    html += '<section class="panel" aria-labelledby="stats-by-month">' +
      '<h3 class="panel__title" id="stats-by-month">按月</h3>' +
      '<table class="ledger"><thead><tr><th>月份</th><th class="num">样本</th>' +
      '<th class="num">胜率%</th><th class="num">平均收益%</th></tr></thead><tbody>';
    monthly.forEach(m => {
      const cls = m.avg_ret > 0 ? 'up' : (m.avg_ret < 0 ? 'down' : 'flat');
      html += `<tr><td class="mono">${esc(m.month)}</td><td class="num">${m.n}</td>` +
        `<td class="num">${rate(m.win_rate)}</td>` +
        `<td class="num ${cls}">${signedRet(m.avg_ret)}</td></tr>`;
    });
    html += '</tbody></table></section>';
  }
  html += '</div>';
  el.innerHTML = html;
}

function setSheetDate(date) {
  const el = $('sheet-date');
  if (!el || !date) return;
  el.textContent = date;
  el.setAttribute('datetime', date);
}

function render(date) {
  setSheetDate(date);
  showBoardLoading();
  fetchPicks(date).then(data => {
    whenBoardReady(() => {
      state.data = data;
      state.sort = { key: 'score', dir: -1 };
      drawBoard();
    });
  }).catch(() => {
    const board = $('board');
    if (board) board.innerHTML = '<div class="empty-state">数据加载失败</div>';
  });
}

function loadDates() {
  fetchDates().then(d => {
    const v = fillDateSelect(d.dates);
    setDateFilterState('d', '', '');
    if (v) {
      setSheetDate(v);
      render(v);
    } else {
      const board = $('board');
      if (board) board.innerHTML = '<div class="empty-state">暂无选股数据</div>';
    }
  }).catch(() => {
    setDateFilterState('d', 'error', '日期加载失败');
    const board = $('board');
    if (board) board.innerHTML = '<div class="empty-state">日期加载失败</div>';
  });
}

function refresh(sync) {
  const btnRecalc = $('btn-recalc');
  const btnSync = $('btn-sync');
  if (btnRecalc) btnRecalc.disabled = true;
  if (btnSync) btnSync.disabled = true;
  setStatus('任务已提交…', 'alert-info');

  postRefresh(sync).then(data => {
    pollJob(data.job_id,
      (d) => { setProgress(d.progress); setLog(d.log); setStatus('任务进行中…', 'alert-info'); },
      (d) => {
        setStatus(d.message, 'alert-success');
        if (btnRecalc) btnRecalc.disabled = false;
        if (btnSync) btnSync.disabled = false;
        if (window.refreshDashboard) window.refreshDashboard();
        loadDates();
      },
      (d) => {
        setStatus('任务失败：' + (d.message || '未知错误'), 'alert-danger');
        if (btnRecalc) btnRecalc.disabled = false;
        if (btnSync) btnSync.disabled = false;
      }
    );
  }).catch(err => {
    if (err.status === 409) setStatus('已有任务进行中', 'alert-warning');
    else setStatus('提交失败', 'alert-danger');
    if (btnRecalc) btnRecalc.disabled = false;
    if (btnSync) btnSync.disabled = false;
  });
}

document.addEventListener('DOMContentLoaded', () => {
  const dateSelect = $('d');
  if (dateSelect) dateSelect.addEventListener('change', () => render(dateSelect.value));

  const searchInput = $('q');
  const searchClear = $('q-clear');
  const syncClear = () => {
    if (searchClear) searchClear.hidden = !(searchInput && searchInput.value);
  };
  const clearSearch = () => {
    if (!searchInput) return;
    searchInput.value = '';
    state.filter = '';
    syncClear();
    drawBoard();
    searchInput.focus();
  };
  if (searchInput) {
    searchInput.addEventListener('input', () => {
      state.filter = searchInput.value.trim();
      syncClear();
      drawBoard();
    });
    // 原生 search 清空（部分浏览器仍会触发）与 Escape 都走同一条清空路径
    searchInput.addEventListener('search', syncClear);
    searchInput.addEventListener('keydown', e => {
      if (e.key === 'Escape' && searchInput.value) clearSearch();
    });
  }
  if (searchClear) searchClear.addEventListener('click', clearSearch);
  syncClear();

  const sortSelect = $('sort-select');
  if (sortSelect) sortSelect.addEventListener('change', () => {
    const parts = sortSelect.value.split(':');
    state.sort = { key: parts[0], dir: Number(parts[1]) || -1 };
    drawBoard();
  });

  const btnRecalc = $('btn-recalc');
  if (btnRecalc) btnRecalc.addEventListener('click', () => refresh(false));

  const btnSync = $('btn-sync');
  if (btnSync) btnSync.addEventListener('click', () => refresh(true));

  const board = $('board');
  if (board) board.addEventListener('click', e => {
    const btn = e.target.closest('[data-sort]');
    if (!btn) return;
    const key = btn.dataset.sort;
    if (state.sort.key === key) {
      state.sort.dir = -state.sort.dir;
    } else {
      state.sort.key = key;
      state.sort.dir = -1;
    }
    drawBoard();
  });

  startDashboard();
  loadDates();
  fetchStats().then(drawStats).catch(() => {});
});
