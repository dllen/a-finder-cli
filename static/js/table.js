// Shared ledger rendering and sorting for both screens.

import { esc, fmt, fmtScore } from './dom.js?v=577d23b0';

// 既有板块顺序（均线首组）必须保持；「高胜率」是后来出现的组，追加在既有组之后。
// 未知 kind 按 zh-CN 排序追加在最后。
const KIND_ORDER = ['均线', '买入信号', '信号策略', '多因子', '高胜率'];

export function sortRows(rows, key, dir, cols) {
  if (!key) return rows;
  const col = cols.find(c => c.key === key);
  const type = col ? col.type : 'num';
  return rows.slice().sort((a, b) => {
    const va = a[key], vb = b[key];
    if (va == null && vb == null) return 0;
    if (va == null) return 1;
    if (vb == null) return -1;
    if (type === 'num') return (va - vb) * dir;
    return String(va).localeCompare(String(vb), 'zh-CN') * dir;
  });
}

function retParts(v) {
  if (v == null) return { cls: 'flat', text: '无' };
  const cls = v > 0 ? 'up' : (v < 0 ? 'down' : 'flat');
  return { cls, text: (v > 0 ? '+' : '') + v.toFixed(2) };
}

function pctCell(v) {
  const { cls, text } = retParts(v);
  return `<td class="num ${cls}">${text}</td>`;
}

function sortHead(cols, sortState) {
  let html = '<th class="rank-col">排名</th>';
  cols.forEach(c => {
    const active = sortState.key === c.key;
    const dir = active ? (sortState.dir === -1 ? 'desc' : 'asc') : '';
    const aria = dir === 'desc' ? 'descending' : (dir === 'asc' ? 'ascending' : 'none');
    html += `<th class="${c.cls} sortable${active ? ' is-sorted' : ''}" aria-sort="${aria}"` +
      `${dir ? ` data-dir="${dir}"` : ''}>` +
      `<button type="button" class="th-sort" data-sort="${c.key}">${esc(c.label)}` +
      (active ? '<span class="sort-mark" aria-hidden="true"></span>' : '') + '</button></th>';
  });
  return html + '</tr>';
}

export function renderPicksBoard(container, groups, cols, sortState, filterText) {
  let html = '';
  let anyGroup = false;
  let anyVisible = false;

  // ⚠️ 2026-12-23：原来硬编码 4 个 kind ⇒「高胜率」组永远不渲染
  // （实测 280/315 个导出 JSON 含该 kind）。改为**从数据取**，
  // 并按 KIND_ORDER（既有顺序 + 高胜率）排序，新板块追加在后面。
  const kinds = Object.keys(groups).sort((a, b) => {
    const ia = KIND_ORDER.indexOf(a), ib = KIND_ORDER.indexOf(b);
    if (ia === -1 && ib === -1) return a.localeCompare(b, 'zh-CN');
    if (ia === -1) return 1;
    if (ib === -1) return -1;
    return ia - ib;
  });
  kinds.forEach(kind => {
    const rs = groups[kind] || [];
    if (!rs.length) return;
    if (!rs.some(r => r.score != null)) return;
    anyGroup = true;

    const topScore = rs.reduce((m, r) => r.score != null && r.score > m ? r.score : m, 0);
    const filtered = rs.filter(r => matchFilter(r, filterText));
    const rows = sortRows(filtered, sortState.key, sortState.dir, cols);
    if (!rows.length) return;
    anyVisible = true;

    const count = filterText ? `${rows.length} / ${rs.length} 条` : `${rs.length} 条`;

    html += '<section class="group">' +
      `<div class="group__head"><h2 class="group__title">${esc(kind)}</h2>` +
      `<span class="group__count">${count}</span></div>`;

    html += '<div class="table-wrap"><table class="ledger"><thead><tr>' +
      sortHead(cols, sortState) + '</thead><tbody>';
    rows.forEach((r, i) => {
      const top = r.score != null && r.score === topScore;
      html += `<tr class="${top ? 'is-top' : ''}">` +
        `<td class="rank-col"><span class="rank">${i + 1}</span></td>` +
        `<td class="code">${esc(r.code)}</td><td class="name">${esc(r.name)}</td>` +
        `<td class="strategy">${esc(r.strategy)}</td>` +
        `<td class="num">${fmt(r.buy)}</td><td class="num">${fmt(r.stop)}</td><td class="num">${fmt(r.target)}</td>` +
        pctCell(r.day_pct) + pctCell(r.ret_pct) +
        `<td class="num"><span class="score">${fmtScore(r.score)}</span></td></tr>`;
    });
    html += '</tbody></table></div>';

    html += '<ul class="ledger-list">';
    rows.forEach((r, i) => {
      const top = r.score != null && r.score === topScore;
      const day = retParts(r.day_pct);
      const ret = retParts(r.ret_pct);
      html += '<li class="ledger-row">' +
        '<div class="ledger-row__head">' +
        `<span class="rank">${i + 1}</span>` +
        `<span class="code">${esc(r.code)}</span>` +
        `<span class="ledger-row__name">${esc(r.name)}</span>` +
        `<span class="score${top ? ' is-top' : ''}">${fmtScore(r.score)}</span>` +
        '</div>' +
        '<div class="kv-grid">' +
        `<span class="k">策略</span><span class="v wrap">${esc(r.strategy)}</span>` +
        `<span class="k">买入</span><span class="v">${fmt(r.buy)}</span>` +
        `<span class="k">止损</span><span class="v">${fmt(r.stop)}</span>` +
        `<span class="k">目标</span><span class="v">${fmt(r.target)}</span>` +
        `<span class="k">涨跌</span><span class="v ${day.cls}">${day.text}</span>` +
        // 收益只在有「之后」的收盘时才有意义；最新榜单那天没有，就不占一行
        (r.ret_pct == null ? '' : `<span class="k">收益</span><span class="v ${ret.cls}">${ret.text}</span>`) +
        '</div></li>';
    });
    html += '</ul></section>';
  });

  container.innerHTML = anyVisible ? html
    : `<div class="empty-state">${anyGroup ? '无匹配筛选结果' : '该日期暂无选股数据'}</div>`;
}

function matchFilter(r, q) {
  if (!q) return true;
  q = q.toLowerCase();
  return String(r.code).toLowerCase().includes(q) ||
         String(r.name).toLowerCase().includes(q) ||
         String(r.strategy).toLowerCase().includes(q);
}
