"""每日简报前端：类名迁移完整性（2026-12-06）。

背景：下线 ETF 模块时删掉了 etf-dashboard.css，连带删掉了 briefing.js 仍在用的
.etf-tag / .etf-up / .etf-down / .etf-flat / .etf-source 定义 —— 简报页因此失去
红字、胶囊标签、绿字。本文件锁死「迁移已完成且无残留」。
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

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
