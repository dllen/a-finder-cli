"""每日简报前端：类名迁移完整性（2026-12-06）。

背景：下线 ETF 模块时删掉了 etf-dashboard.css，连带删掉了 briefing.js 仍在用的
.etf-tag / .etf-up / .etf-down / .etf-flat / .etf-source 定义 —— 简报页因此失去
红字、胶囊标签、绿字。本文件锁死「迁移已完成且无残留」。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

#: 已迁移走的旧类名（不得再出现在简报相关文件里）
RETIRED_CLASSES = ("etf-tag", "etf-up", "etf-down", "etf-flat", "etf-source")

#: 简报相关的前端文件
BRIEFING_FRONTEND = (
    ROOT / "static" / "js" / "briefing.js",
    ROOT / "templates" / "briefing.html",
    ROOT / "static" / "css" / "briefing.css",
)


class TestRetiredClasses:
    def test_no_retired_class_left(self):
        """简报前端不得再引用已下线的 etf-* 类名。"""
        offenders = []
        for path in BRIEFING_FRONTEND:
            text = path.read_text(encoding="utf-8")
            for name in RETIRED_CLASSES:
                if name in text:
                    offenders.append(f"{path.relative_to(ROOT)}: {name}")
        assert not offenders, "仍有已下线的类名残留: " + ", ".join(offenders)

    def test_new_classes_are_defined_in_css(self):
        """新类名必须在 briefing.css 里有定义（否则等于没样式）。"""
        css = (ROOT / "static" / "css" / "briefing.css").read_text(encoding="utf-8")
        for name in ("briefing-chip", "briefing-up", "briefing-down",
                     "briefing-flat", "briefing-source"):
            assert f".{name}" in css, f".{name} 未在 briefing.css 中定义"

    def test_up_uses_red_semantic_token(self):
        """涨必须用 --color-up（A 股红），跌用 --color-down（绿）。"""
        css = (ROOT / "static" / "css" / "briefing.css").read_text(encoding="utf-8")
        up = re.search(r"\.briefing-up\s*\{[^}]*\}", css)
        assert up, "找不到 .briefing-up 定义"
        assert "--color-up" in up.group(0), ".briefing-up 必须用 --color-up（涨=红）"
        assert "--color-ok" not in up.group(0), ".briefing-up 不能用 --color-ok（A 股涨是红）"
        down = re.search(r"\.briefing-down\s*\{[^}]*\}", css)
        assert down, "找不到 .briefing-down 定义"
        assert "--color-down" in down.group(0), ".briefing-down 必须用 --color-down（跌=绿）"

    def test_js_syntax_valid(self):
        """node --check 确认 JS 语法正确。"""
        node = shutil.which("node")
        if not node:
            return  # 环境无 node，跳过
        r = subprocess.run(
            [node, "--check", str(ROOT / "static" / "js" / "briefing.js")],
            capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

class TestBriefingRendering:
    """渲染层：市场概况 / 选股解读 / picks_highlight 断链（§5.2）。"""

    def _js_source(self):
        return (ROOT / "static" / "js" / "briefing.js").read_text(encoding="utf-8")

    def test_render_functions_exist(self):
        """briefing.js 必须有 renderOverview 与 renderInsight。"""
        js = self._js_source()
        assert "function renderOverview(" in js, "缺 renderOverview"
        assert "function renderInsight(" in js, "缺 renderInsight"

    def test_overview_and_insight_containers_in_template(self):
        """模板里要有两个新容器。"""
        html = (ROOT / "templates" / "briefing.html").read_text(encoding="utf-8")
        assert 'id="briefing-overview"' in html, "缺 #briefing-overview 容器"
        assert 'id="briefing-insight"' in html, "缺 #briefing-insight 容器"

    def test_picks_highlight_is_actually_rendered(self):
        """picks_highlight 的断链必须修好（原来产出即丢弃）。"""
        js = self._js_source()
        assert "picks_highlight" in js, "前端从不读 picks_highlight（断链）"
        assert "pick-card" in js, "picks_highlight 没有用 .pick-card 渲染"

    def test_breadth_bar_colors_follow_bucket_sign(self):
        """宽度条按档位中点判色 —— 不能靠标签里的字符位置。

        「<=+3%」这类标签的 '-' 不在开头，靠 indexOf 会把最大的一档画成灰色。
        """
        js = self._js_source()
        assert "function bucketMid(" in js, "缺 bucketMid（靠标签字符判色不可靠）"
        assert 'briefing-bar__seg--down' in js or "breadth-bar__seg--down" in js
        # 渲染时必须走 bucketMid
        assert "bucketMid(d.label)" in js, "渲染宽度条时没有用 bucketMid"

    def test_escapes_llm_output(self):
        """LLM 产出的 text/reason 不可信，必须转义后再插入 DOM。"""
        js = self._js_source()
        assert "from './dom.js'" in js, "必须复用 dom.js 的 esc / $"
        assert "function escapeHtml" not in js, "自造 escapeHtml 已废弃"
        # 所有会渲染 data 的函数里都必须用上 esc
        for fn in ("renderOverview", "renderRegime", "renderInsight",
                   "renderTimeline", "renderEvents",
                   "renderStockAdvice", "renderCbAdvice"):
            start = js.index("function " + fn + "(")
            body = js[start:start + 4000]
            assert "esc(" in body, fn + " 未对 LLM 产出做转义"

    def test_empty_data_hides_the_block(self):
        """数据为空时整块不渲染（不占版面）。"""
        js = self._js_source()
        for fn in ("renderOverview", "renderInsight"):
            start = js.index("function " + fn + "(")
            body = js[start:start + 4000]
            assert 'innerHTML = ""; return' in body, fn + " 未处理空数据"

class TestBriefingDateFilter:
    """简报页日期筛选（§6）。"""

    def test_template_uses_date_filter_macro(self):
        """模板必须 import 并使用 date_filter 宏。"""
        html = (ROOT / "templates" / "briefing.html").read_text(encoding="utf-8")
        assert "components/date_filter.html" in html, "未 import date_filter 宏"
        assert "date_filter(" in html, "未调用 date_filter 宏"
        assert "briefing-date" in html, "select id 未与 JS 一致"

    def test_js_fills_options_and_handles_change(self):
        """JS 必须填选项并监听 change。"""
        js = (ROOT / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
        assert "briefing-date" in js, "JS 未引用 select id"
        assert "addEventListener" in js and "change" in js, "JS 未监听 change 事件"

    def test_does_not_modify_shared_date_filter_module(self):
        """date-filter.js 是共享组件 —— 不该为了简报去改它。

        它是自包含的（MutationObserver 自动增强 + 自动 dispatch change），
        各页面照旧填选项即可。
        """
        js = (ROOT / "static" / "js" / "date-filter.js").read_text(encoding="utf-8")
        assert "briefing" not in js, "不该在共享的 date-filter.js 里加简报专属逻辑"


class TestStrategyEvidenceTable:
    """策略证据表（spec §6）。"""

    def test_renders_six_columns(self):
        js = (ROOT / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
        for col in ("策略", "只数", "历史胜率", "期望", "稳定性", "建议止损"):
            assert col in js, "表头缺列：" + col
        assert "strategy_mix" in js, "没读 strategy_mix"

    def test_none_stop_has_explaining_title(self):
        """建议止损为 None 时必须带 title 解释，不能只显示破折号。"""
        js = (ROOT / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
        assert "负期望，按凯利口径不宜开仓" in js

    def test_marks_insufficient_samples(self):
        """enough_samples=false 的行必须标「样本少」。"""
        js = (ROOT / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
        assert "样本少" in js
        assert "enough_samples" in js

    def test_footnote_counts_three_gates(self):
        """脚注要数「同时满足 正期望 / 稳定 / 样本充足」的个数。"""
        js = (ROOT / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
        assert "正期望" in js and "稳定" in js and "样本充足" in js

    def test_handles_old_payload_without_new_fields(self):
        """旧 payload（没有新字段）必须仍能渲染（spec §8 硬要求）。

        靠的是两处防御：strategy_mix 缺省为空数组、数值字段 == null 时显示破折号。
        这里锁住这两处机制，而不是去模拟 DOM。
        """
        js = (ROOT / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
        assert "pi.strategy_mix || []" in js, "缺 strategy_mix 时应降级为空数组"
        assert "m.expectancy_pct" in js and "== null" in js, "缺 expectancy_pct 时应显示破折号"

    def test_muted_class_defined_in_css(self):
        css = (ROOT / "static" / "css" / "briefing.css").read_text(encoding="utf-8")
        assert ".briefing-muted" in css

    def test_js_syntax_valid(self):
        r = subprocess.run(["node", "--check",
                            str(ROOT / "static" / "js" / "briefing.js")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


class TestMarketRegimeRendering:
    """市场状态块的渲染（第二期）。"""

    def _js_source(self):
        return (ROOT / "static" / "js" / "briefing.js").read_text(encoding="utf-8")

    def test_render_function_exists(self):
        js = self._js_source()
        assert "function renderRegime(" in js, "缺 renderRegime"

    def test_container_in_template(self):
        html = (ROOT / "templates" / "briefing.html").read_text(encoding="utf-8")
        assert 'id="briefing-regime"' in html, "缺 #briefing-regime 容器"

    def test_called_in_both_render_paths(self):
        """LLM 版与兜底版都要调用（漏一个 => 那个视图没有状态块）。"""
        js = self._js_source()
        assert js.count("renderRegime(") >= 3, (
            "renderRegime 只定义了没调用，或只在一个渲染路径里调用")

    def test_merges_regime_from_input(self):
        """⚠️ LLM 叙事版的 JSON 里没有 market_regime ——

        不从 briefing-input 合并的话，「市场状态」块在 LLM 版页面会整个消失。
        """
        js = self._js_source()
        assert "data.market_regime = input.market_regime" in js, (
            "LLM 路径没把 market_regime 从 briefing-input 合并过来")

    def test_empty_regime_hides_block(self):
        """数据为空 ⇒ 整块不渲染（沿用「不占版面」原则）。"""
        js = self._js_source()
        assert "if (!mr.regime) { host.innerHTML = \"\"; return; }" in js, (
            "空数据时应该整块不渲染")

    def test_no_f_star_in_payload(self):
        """f* 仍然不能进简报（RSI超卖 f*=17.2 ⇒ 会被误读成满仓）。"""
        js = self._js_source()
        assert "f_star" not in js, "前端不该引用 f_star"


def test_briefing_js_escapes_all_llm_fields():
    """LLM 产物直接进 innerHTML ⇒ XSS。必须全部走 esc。"""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
    # 自造 escapeHtml 是错的 —— 必须用 dom.js 的 esc
    assert "function escapeHtml" not in src
    assert "from './dom.js'" in src
    for needle in ("intraday_nodes", "events", "picks", "alerts"):
        assert needle in src


def test_briefing_js_does_not_gate_on_input_date():
    """briefing-input.json 只有当天一份 ⇒ 用 input.date === date 把门 ⇒ 历史日期全是空页。"""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
    assert "input.date === date" not in src


def test_briefing_js_reads_dated_input_archive():
    """历史日期要读按日期归档的 briefing-input-<date>.json（否则还是空页）。"""
    from pathlib import Path
    js = (Path(__file__).resolve().parent.parent / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
    api = (Path(__file__).resolve().parent.parent / "static" / "js" / "api.js").read_text(encoding="utf-8")
    assert "fetchBriefingInput(date)" in js, "loadBriefing 没按日期取 input"
    assert "briefing-input-" in api, "api.js 没读按日期归档的 input"


# ---------------------------------------------------------------------------
# 真·行为回归：用 Node 假 DOM 跑 briefing.js，给每个字段喂 XSS 载荷。
# 子串断言（"esc(" 出现在 renderer 里）抓不到「删掉 node.text 的 esc 仍全绿」。
# ---------------------------------------------------------------------------

_BRIEFING_DOM_HARNESS = textwrap.dedent(
    r'''
    import { readFileSync } from 'node:fs';
    import { pathToFileURL } from 'node:url';

    const [payloadPath, jsPath] = process.argv.slice(2);
    const payload = JSON.parse(readFileSync(payloadPath, 'utf8'));
    const ids = ['briefing-overview', 'briefing-regime', 'briefing-insight',
                 'briefing-timeline', 'briefing-events', 'briefing-stock',
                 'briefing-cb', 'briefingDate', 'briefingVersion', 'briefing-date',
                 'status'];
    const els = {};
    function makeEl(id) {
      const el = {
        id, innerHTML: '', textContent: '', value: '', className: '',
        listeners: {},
        appendChild() {},
        addEventListener(type, fn) { this.listeners[type] = fn; },
      };
      els[id] = el;
      return el;
    }
    ids.forEach(makeEl);
    globalThis.Option = class { constructor(text, value) { this.text = text; this.value = value; } };
    globalThis.document = {
      readyState: 'complete',
      getElementById(id) { return els[id] || null; },
      addEventListener() {},
      querySelectorAll() { return []; },
      querySelector() { return null; },
    };
    globalThis.window = { APP_MODE: 'static', DATA_PREFIX: '' };

    const responses = payload.responses || {};
    const calls = [];
    globalThis.fetch = async (raw) => {
      let url = String(raw);
      if (!url.startsWith('/')) url = '/' + url;
      calls.push(url);
      if (Object.prototype.hasOwnProperty.call(responses, url)) {
        return { ok: true, status: 200, json: async () => responses[url] };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    };

    await import(pathToFileURL(jsPath).href);
    for (let i = 0; i < 300; i++) {
      if (els['briefing-stock'].innerHTML || els['briefing-timeline'].innerHTML) break;
      await new Promise((r) => setTimeout(r, 10));
    }
    await new Promise((r) => setTimeout(r, 50));
    process.stdout.write(JSON.stringify({
      html: Object.fromEntries(ids.map((id) => [id, els[id].innerHTML])),
      calls,
    }));
    '''
)


def _run_briefing_dom(tmp_path, *, llm, input_payload, date="2026-11-24"):
    node = shutil.which("node")
    if not node:
        pytest.skip("环境没有 node，跳过 briefing.js 假 DOM 渲染测试")
    responses = {
        "/data/briefing-dates.json": {"dates": [date] if llm is not None else []},
        "/data/briefing-input.json": input_payload,
        f"/data/briefing-input-{date}.json": input_payload,
    }
    if llm is not None:
        responses[f"/data/briefing-{date}.json"] = llm
    payload_path = tmp_path / "briefing_dom_payload.json"
    payload_path.write_text(json.dumps({"responses": responses}, ensure_ascii=False),
                            encoding="utf-8")
    harness = tmp_path / "briefing_dom_harness.mjs"
    harness.write_text(_BRIEFING_DOM_HARNESS, encoding="utf-8")
    result = subprocess.run(
        [node, str(harness), str(payload_path),
         str(ROOT / "static" / "js" / "briefing.js")],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, f"node 假 DOM 渲染失败：\n{result.stderr}"
    return json.loads(result.stdout)


def _xss_fields(date="2026-11-24"):
    """每个会被 innerHTML 消费的字段都塞一个带 marker 的 <img onerror> 载荷。"""
    def p(marker):
        return f'<img src=x data-xss="{marker}">'

    llm = {
        "date": date,
        "market_summary": p("market_summary"),
        "picks_commentary": p("picks_commentary"),
        "intraday_date": p("intraday_date"),
        "intraday_nodes": [{"time": p("node.time"), "text": p("node.text")}],
        "events": [{"date": "2026-" + p("event.date"), "type": p("event.type"),
                    "detail": p("event.detail")}],
        "picks_highlight": [{"name": p("highlight.name"), "code": p("highlight.code"),
                             "strategy": p("highlight.strategy"),
                             "reason": p("highlight.reason"), "day_pct": 1.0}],
    }
    inp = {
        "date": date,
        "intraday_date": "",
        "intraday": None,
        "sectors": {"top_inflow": [], "top_outflow": []},
        "recent_events": [],
        "market_overview": {
            "trade_date": date, "advancing": 2, "declining": 1, "unchanged": 0,
            "distribution": [{"label": p("overview.label"), "count": 1}],
            "volume_ratio_20d": 1.0,
        },
        "market_regime": {
            "regime": p("regime.regime"),
            "confidence": 0.5,
            "layers": {p("regime.regime"): [
                {"strategy": p("regime.strategy"), "n": 5, "expectancy_pct": 1.0,
                 "implied_stop_pct": 1.0, "usable": True}]},
        },
        "picks_insight": {
            "total": 1, "priced": 1, "unpriced": 0, "positive_pct": 100.0,
            "beat_market_pct": 100.0, "avg_day_pct_vs_market": 0.1,
            "strategy_mix": [{
                "strategy": p("mix.strategy"), "count": 1, "avg_score": 80.0,
                "hist_n": 40, "hist_win_rate": 50.0, "expectancy_pct": 1.0,
                "stable": True, "enough_samples": True, "implied_stop_pct": 1.0,
            }],
        },
        "track_record": {},
        "stock_advice": {"buy": [{
            "code": p("stock.code"), "name": p("stock.name"),
            "strategy": p("stock.strategy"), "buy": 1.0, "stop": 1.0,
            "target": 2.0, "rr": 1.0, "upside_pct": 10.0}]},
        "cb_advice": {
            "buy": [{
                "code": p("cb.code"), "name": p("cb.name"), "price": 1.0,
                "stop": 1.0, "target": 2.0, "score": 1.0,
                "reason": p("cb.reason"), "risk_note": p("cb.risk_note")}],
            "alerts": [{
                "code": p("alert.code"), "name": p("alert.name"),
                "type": p("alert.type"), "reason": p("alert.reason")}],
        },
    }
    markers = [
        "market_summary", "picks_commentary", "intraday_date", "node.time",
        "node.text", "event.date", "event.type", "event.detail",
        "highlight.name", "highlight.code", "highlight.strategy",
        "highlight.reason", "overview.label", "regime.regime", "regime.strategy",
        "mix.strategy", "stock.code", "stock.name", "stock.strategy",
        "cb.code", "cb.name", "cb.reason", "cb.risk_note",
        "alert.code", "alert.name", "alert.type", "alert.reason",
    ]
    return llm, inp, markers


def test_briefing_dom_escapes_every_llm_field(tmp_path):
    """真渲染：任何字段里出现 <img onerror> 都不能变成可执行 HTML。"""
    date = "2026-11-24"
    llm, inp, markers = _xss_fields(date)
    out = _run_briefing_dom(tmp_path, llm=llm, input_payload=inp, date=date)
    combined = "\n".join(out["html"].values())
    assert "<img" not in combined, "有字段未转义直接进 innerHTML"
    for marker in markers:
        assert f"data-xss=&quot;{marker}&quot;" in combined, \
            f"{marker} 的 XSS 载荷没有渲染出来（或没转义）"
    # LLM 叙事版 + dated input 的硬数据都必须合上
    assert "市场概况" in out["html"]["briefing-overview"]
    assert "股票买入建议" in out["html"]["briefing-stock"]


def test_briefing_dom_escapes_every_field_in_data_only_fallback(tmp_path):
    """无 LLM 叙事版时的数据兜底路径也要全量转义。"""
    date = "2026-11-24"
    _llm, inp, markers = _xss_fields(date)
    out = _run_briefing_dom(tmp_path, llm=None, input_payload=inp, date=date)
    combined = "\n".join(out["html"].values())
    assert "<img" not in combined, "兜底路径有字段未转义"
    for marker in markers:
        if marker in ("market_summary", "picks_commentary", "intraday_date",
                      "node.time", "node.text", "event.date", "event.type",
                      "event.detail", "highlight.name", "highlight.code",
                      "highlight.strategy", "highlight.reason"):
            continue  # 这些只在 LLM 叙事版里有
        assert f"data-xss=&quot;{marker}&quot;" in combined, marker
    assert "市场概况" in out["html"]["briefing-overview"]
