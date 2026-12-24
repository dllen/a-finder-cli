"""research 页的模板与渲染。"""
import json
import math
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CSS_DIR = ROOT / "static" / "css"
RESEARCH_CSS = CSS_DIR / "research.css"
RESEARCH_HTML = ROOT / "templates" / "research.html"
STATE_NAMES = ("active", "paper", "oos", "draft", "degraded", "rejected")


def test_template_exists():
    assert RESEARCH_HTML.exists()


def test_nav_has_research_link():
    nav = (ROOT / "templates" / "components" / "nav.html").read_text(encoding="utf-8")
    assert 'data-nav="research"' in nav
    assert "/research" in nav


def test_base_includes_research_css():
    base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    assert "css/research.css" in base


def test_tokens_have_state_colors():
    """状态色必须独立 —— 不能复用涨跌色（tokens.css 把涨绑在 --color-bad 上）。"""
    css = (CSS_DIR / "tokens.css").read_text(encoding="utf-8")
    for name in STATE_NAMES:
        assert re.search(rf"--color-state-{name}\s*:", css), f"缺状态色 token --color-state-{name}"
        assert re.search(rf"--color-state-{name}-ink\s*:", css), f"缺状态文字色 token --color-state-{name}-ink"


def test_research_css_does_not_reuse_price_colors():
    css = RESEARCH_CSS.read_text(encoding="utf-8")
    assert "--color-up" not in css
    assert "--color-bad" not in css


def test_gate_mark_selectors_match_js_lowercase():
    """Task 13 的 JS 会 toLowerCase() 拼 gate-mark--pass，类名必须小写。"""
    css = RESEARCH_CSS.read_text(encoding="utf-8")
    for mark in ("pass", "fail", "partial", "unavailable"):
        assert f".gate-mark--{mark}" in css
        assert f".gate-mark--{mark.upper()}" not in css


def test_overview_is_not_itself_a_grid():
    """#research-overview 里 JS 会插入 h3 + .strategy-cards；外层不能再是 grid。"""
    html = RESEARCH_HTML.read_text(encoding="utf-8")
    tag = re.search(r'<div[^>]*id="research-overview"[^>]*>', html)
    assert tag, "模板缺 #research-overview"
    assert "strategy-cards" not in tag.group(0)


def test_research_css_defines_section_and_group_spacing():
    css = RESEARCH_CSS.read_text(encoding="utf-8")
    assert re.search(r"^\.section\s*\{", css, re.MULTILINE)
    assert re.search(r"^\.research-group\s*\{", css, re.MULTILINE)
    assert re.search(r"^\.research-group:first-child\s*\{", css, re.MULTILINE)


def test_research_css_only_uses_defined_custom_properties():
    research = RESEARCH_CSS.read_text(encoding="utf-8")
    defined = set()
    for path in CSS_DIR.glob("*.css"):
        defined.update(re.findall(r"(--[A-Za-z0-9_-]+)\s*:", path.read_text(encoding="utf-8")))
    used = set(re.findall(r"var\(\s*(--[A-Za-z0-9_-]+)", research))
    assert not (used - defined), f"未定义的自定义属性: {sorted(used - defined)}"


def test_template_has_all_render_targets_and_js_hook():
    html = RESEARCH_HTML.read_text(encoding="utf-8")
    for element_id in ("research-meta", "research-warnings", "research-overview",
                       "research-gates", "research-metrics", "research-oos"):
        assert f'id="{element_id}"' in html, f"模板缺 #{element_id}"
    assert "js/research.js" in html
    assert re.search(r'<section[^>]*id="research-warnings"[^>]*aria-live="polite"', html)


def test_template_notes_thresholds_are_v1_initial_values():
    """spec §13.6：阈值是 v1 初值，页面必须注明。"""
    html = RESEARCH_HTML.read_text(encoding="utf-8")
    assert "v1 初值" in html
    assert "依据首轮基准分布制定" in html
    assert "可版本化调整" in html


def test_template_notes_holding_period_extension():
    """spec §7.2：本期只有 10 日口径，20/60/120/250 日是第二期扩展。"""
    html = RESEARCH_HTML.read_text(encoding="utf-8")
    assert "10 个交易日" in html
    assert "20/60/120/250 日" in html
    assert "第二期扩展" in html


def _oklch_luminance(value: str) -> float:
    match = re.search(r"oklch\(\s*([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s*\)", value)
    assert match, f"不是 oklch(...) 值: {value}"
    lightness, chroma, hue = (float(v) for v in match.groups())

    a = chroma * math.cos(math.radians(hue))
    b = chroma * math.sin(math.radians(hue))
    l_ = lightness + 0.3963377774 * a + 0.2158037573 * b
    m_ = lightness - 0.1055613458 * a - 0.0638541728 * b
    s_ = lightness - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_ ** 3, m_ ** 3, s_ ** 3

    red = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    green = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    blue = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s

    def clamp(v: float) -> float:
        return max(0.0, min(1.0, v))

    return 0.2126 * clamp(red) + 0.7152 * clamp(green) + 0.0722 * clamp(blue)


def _token_value(block: str, token: str) -> str:
    match = re.search(rf"{re.escape(token)}\s*:\s*([^;]+);", block)
    assert match, f"缺 token {token}"
    return match.group(1).strip()


def test_state_badge_contrast_meets_wcag_aa():
    css = (CSS_DIR / "tokens.css").read_text(encoding="utf-8")
    light = css.split("/* Dark mode", 1)[0]
    dark = re.search(r'\[data-mode="dark"\]\s*\{([^}]*)\}', css).group(1)
    auto_dark = re.search(r":root:not\(\[data-mode\]\)\s*\{([^}]*)\}", css).group(1)
    for mode, block in (("light", light), ("dark", dark), ("auto-dark", auto_dark)):
        for name in STATE_NAMES:
            bg = _token_value(block, f"--color-state-{name}")
            ink = _token_value(block, f"--color-state-{name}-ink")
            lum_bg = _oklch_luminance(bg)
            lum_ink = _oklch_luminance(ink)
            ratio = (max(lum_bg, lum_ink) + 0.05) / (min(lum_bg, lum_ink) + 0.05)
            assert ratio >= 4.5, f"{mode} --color-state-{name} 对比度 {ratio:.2f} < 4.5"


def test_research_js_escapes_unavailable_reason():
    """自由文本进 innerHTML 前必须走 esc —— briefing.js 就是漏了这一半。"""
    src = (ROOT / "static" / "js" / "research.js").read_text(encoding="utf-8")
    assert "esc(" in src
    # 不可得原因、caveat、状态理由都是自由文本
    for needle in ("reason", "caveats", "state_reason"):
        assert needle in src


def test_research_js_does_not_reimplement_escape():
    """不要自造 escapeHtml —— 复用 dom.js 的 esc（briefing.js 的教训）。"""
    src = (ROOT / "static" / "js" / "research.js").read_text(encoding="utf-8")
    assert "function escapeHtml" not in src
    assert "from './dom.js'" in src


def test_research_js_renders_unavailable_as_text_not_zero():
    """不可得必须渲染成「不可得 + 原因」，不能是 0 或空白。"""
    src = (ROOT / "static" / "js" / "research.js").read_text(encoding="utf-8")
    assert "不可得" in src


def test_research_js_has_error_state():
    src = (ROOT / "static" / "js" / "research.js").read_text(encoding="utf-8")
    assert "catch" in src


# ---------- Task 13 渲染回归：pytest 里跑 node 假 DOM ----------

GATE_IDS = (
    "data_quality", "oos_economic", "no_single_dependency",
    "param_robustness", "capacity_turnover", "no_unexplained_anomaly",
)
# data_quality=PASS, oos=FAIL, no_single=PARTIAL, param=UNAVAILABLE,
# capacity=PASS, anomaly=PARTIAL
GATE_RESULTS = ("PASS", "FAIL", "PARTIAL", "UNAVAILABLE", "PASS", "PARTIAL")
DIM_IDS = (
    "oos_risk_adjusted", "stability", "drawdown", "calibration",
    "turnover_cost_capacity",
)
DIM_WEIGHTS = (0.30, 0.25, 0.20, 0.15, 0.10)
XSS = '<img src=x onerror=alert(1)>'


def _build_strategy(name, group, rank, total, coverage, *,
                    no_data=False, xss=False, reverse_gates=False):
    gates = []
    for i, gid in enumerate(GATE_IDS):
        result = "UNAVAILABLE" if no_data else GATE_RESULTS[i]
        gates.append({
            "id": gid,
            "result": result,
            "reason": (f"{gid} 不可得" if no_data else f"{gid} 的判定理由"),
            "needs": None,
            "unavailable_sub": [],
            "evidence": {},
        })
    if xss:
        gates[0]["reason"] = XSS + " gate"
    if reverse_gates:
        gates.reverse()

    dims = []
    for i, (did, weight) in enumerate(zip(DIM_IDS, DIM_WEIGHTS)):
        dims.append({
            "id": did,
            "weight": weight,
            "score": None if no_data else round(80.0 - i, 1),
            "coverage": 0.0 if no_data else coverage,
            "reason": "该维度全部子项不可得" if no_data else None,
            "needs": "补齐数据后重算" if no_data else None,
            "unavailable_sub": ["子项不可得"] if no_data else [],
            "unavailable_reason": {},
        })

    if no_data:
        win_rates = {
            "stock_positive": None,
            "stock_excess": None,
            "portfolio_positive_period": None,
            "portfolio_excess": None,
            "probability_calibration": None,
            "calibration_note": "不可得：无预测模型",
            "n_periods": 0,
        }
        risk = {
            "annual_return": None,
            "annual_excess": None,
            "max_drawdown": None,
            "annual_vol": None,
            "sharpe": None,
            "sortino": None,
            "calmar": None,
            "turnover": None,
            "cost": None,
            "cost_note": None,
            "capacity": None,
            "capacity_note": "不可得：无市值字段",
        }
        oos = {
            "dev": {"n": 100},
            "holdout": {"n": 0, "excess": None, "sharpe": None},
            "by_year": [],
            "by_regime": [],
            "by_industry": None,
            "by_industry_note": "不可得：行业分类 0/331",
        }
    else:
        win_rates = {
            "stock_positive": 0.4,
            "stock_excess": 0.3,
            "portfolio_positive_period": 0.6,
            "portfolio_excess": 0.2,
            "probability_calibration": None,
            "calibration_note": "不可得：无预测模型",
            "n_periods": 5,
        }
        risk = {
            "annual_return": 0.15,
            "annual_excess": 0.05,
            "max_drawdown": -0.1,
            "annual_vol": 0.2,
            "sharpe": 1.23,
            "sortino": 1.5,
            "calmar": 0.8,
            "turnover": 0.9,
            "cost": 0.01,
            "cost_note": None,
            "capacity": None,
            "capacity_note": "不可得：无市值字段",
        }
        oos = {
            "dev": {"n": 100},
            "holdout": {"n": 30, "excess": 0.03, "sharpe": 1.1},
            "by_year": [{"year": 2026, "win_rate": 0.4}],
            "by_regime": [{"regime": "bull", "win_rate": 0.5}],
            "by_industry": None,
            "by_industry_note": "不可得：行业分类 0/331",
        }
        if xss:
            win_rates["calibration_note"] = XSS + " calibration"
            risk["capacity_note"] = XSS + " capacity"
            oos["by_industry_note"] = XSS + " industry"

    return {
        "strategy_id": name,
        "display_name": name,
        "family": "信号策略",
        "state": "BACKTESTED" if no_data else "PAPER_TRADING",
        "state_reason": (XSS + " state") if xss else "有回测结果，尚未做样本外验证",
        "state_evidence": {},
        "sample": {},
        "gates": gates,
        "gate_summary": {},
        "score": {
            "total": total,
            "coverage": coverage,
            "coverage_group": group,
            "rank": rank,
            "dimensions": dims,
        },
        "win_rates": win_rates,
        "risk": risk,
        "oos": oos,
        "dead_factors": {},
        "caveats": ([XSS + " caveat"] if xss else []),
    }


def _research_payload():
    # 故意打乱输入顺序，验证渲染层按 「覆盖组（高→中→低）→ 组内 rank」 排。
    strategies = [
        _build_strategy("低覆盖甲", "低覆盖", 2, 40.0, 0.20),
        _build_strategy("中覆盖甲", "中覆盖", 2, 70.0, 0.55),
        _build_strategy("高覆盖乙", "高覆盖", 2, 80.0, 0.72, xss=True),
        _build_strategy("零覆盖丙", "低覆盖", None, None, 0.0, no_data=True),
        _build_strategy("中覆盖乙", "中覆盖", 1, 60.0, 0.52),
        _build_strategy("高覆盖甲", "高覆盖", 1, 92.5, 0.75, reverse_gates=True),
    ]
    return {
        "schema_version": "1.0",
        "as_of_date": "2026-12-24",
        "data_through": "2026-12-23",
        "dataset_version": "sha256:aaa",
        "code_version": "abc123",
        "config_version": "v1",
        "benchmark": {"name": "沪深300"},
        "oos_split": {
            "dev": {"from": "2025-01-01", "to": "2026-01-01"},
            "holdout": {"from": "2026-01-02", "to": "2026-06-01"},
            "embargo_days": 10,
            "caveat": "切分注意 " + XSS,
        },
        "max_possible_coverage": 0.7333,
        "data_warnings": [{"date": "2026-12-23", "issue": "行情不完整 " + XSS}],
        "strategies": strategies,
    }


_DOM_HARNESS = textwrap.dedent(
    r'''
    import { readFileSync } from 'node:fs';
    import { pathToFileURL } from 'node:url';

    const [payloadPath, mode, jsPath, appMode, dataPrefix] = process.argv.slice(2);
    const ids = ['research-meta', 'research-warnings', 'research-overview',
                 'research-gates', 'research-metrics', 'research-oos'];

    function makeEl(id) {
      return {
        id,
        innerHTML: '',
        hidden: false,
        textContent: '',
        _buttons: new Map(),
        querySelectorAll(sel) {
          if (sel !== '[data-dim]') return [];
          const buttons = [];
          const re = /<button[^>]*data-dim="([^"]+)"[^>]*>/g;
          let m;
          while ((m = re.exec(this.innerHTML)) !== null) {
            if (this._buttons.has(m[1])) {
              buttons.push(this._buttons.get(m[1]));
              continue;
            }
            const tag = m[0];
            const attr = (name) => {
              const hit = tag.match(new RegExp(name + '="([^"]*)"'));
              return hit ? hit[1] : null;
            };
            const btn = {
              dataset: { dim: m[1] },
              attrs: {},
              textContent: '展开',
              setAttribute(k, v) { this.attrs[k] = String(v); },
              getAttribute(k) { return this.attrs[k]; },
              addEventListener(type, fn) { if (type === 'click') this.onclick = fn; },
              click() { if (this.onclick) this.onclick(); },
            };
            btn.attrs['aria-expanded'] = attr('aria-expanded');
            btn.attrs['aria-controls'] = attr('aria-controls');
            this._buttons.set(m[1], btn);
            buttons.push(btn);
          }
          return buttons;
        },
      };
    }

    const els = Object.fromEntries(ids.map((id) => [id, makeEl(id)]));
    const dyn = {};
    globalThis.document = {
      getElementById(id) {
        if (els[id]) return els[id];
        if (!dyn[id]) {
          dyn[id] = makeEl(id);
          if (id.startsWith('dim-')) dyn[id].hidden = true;
        }
        return dyn[id];
      },
    };
    globalThis.window = { DATA_PREFIX: dataPrefix || '', APP_MODE: appMode };
    const fetchCalls = [];
    globalThis.fetch = async (url) => {
      fetchCalls.push(String(url));
      if (mode === 'error') throw new Error('boom ' + '<img src=x onerror=alert(1)>');
      return {
        ok: true,
        status: 200,
        json: async () => JSON.parse(readFileSync(payloadPath, 'utf8')),
      };
    };

    await import(pathToFileURL(jsPath).href);
    const done = () => mode === 'error'
      ? els['research-overview'].innerHTML.includes('加载失败')
      : els['research-oos'].innerHTML.length > 0;
    for (let i = 0; i < 200 && !done(); i++) {
      await new Promise((r) => setTimeout(r, 10));
    }

    let click = null;
    if (mode === 'ok') {
      const buttons = els['research-gates'].querySelectorAll('[data-dim]');
      if (buttons.length) {
        const btn = buttons[0];
        const before = btn.getAttribute('aria-expanded');
        const row = document.getElementById('dim-' + btn.dataset.dim);
        const hiddenBefore = row.hidden;
        btn.click();
        click = {
          dim: btn.dataset.dim,
          ariaBefore: before,
          ariaAfter: btn.getAttribute('aria-expanded'),
          hiddenBefore,
          hiddenAfter: row.hidden,
          textAfter: btn.textContent,
        };
      }
    }

    process.stdout.write(JSON.stringify({
      containers: Object.fromEntries(ids.map((id) => [id, els[id].innerHTML])),
      click,
      fetchCalls,
    }));
    '''
)


def _run_research_dom(tmp_path, payload=None, mode="ok", app_mode="static",
                      data_prefix=""):
    node = shutil.which("node")
    if not node:
        pytest.skip("环境没有 node，跳过 research.js 假 DOM 渲染测试")
    harness = tmp_path / "research_dom_harness.mjs"
    harness.write_text(_DOM_HARNESS, encoding="utf-8")
    payload_path = tmp_path / "research.json"
    if payload is not None:
        payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [node, str(harness), str(payload_path), mode,
         str(ROOT / "static" / "js" / "research.js"), app_mode, data_prefix],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, f"node 假 DOM 渲染失败：\n{result.stderr}"
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def research_dom(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("research_dom")
    return _run_research_dom(tmp, _research_payload())


EXPECTED_ORDER = ["高覆盖甲", "高覆盖乙", "中覆盖乙", "中覆盖甲", "低覆盖甲", "零覆盖丙"]


def test_research_js_syntax_check_runs_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("环境没有 node")
    result = subprocess.run(
        [node, "--check", str(ROOT / "static" / "js" / "research.js")],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr


def test_research_js_dom_escapes_free_text(research_dom):
    html = "\n".join(research_dom["containers"].values())
    assert "<img" not in html, "自由文本没有转义就进了 innerHTML"
    assert "&lt;img" in html
    assert "onerror=alert(1)" in html


def test_research_js_dom_sorts_by_coverage_group_then_rank(research_dom):
    for cid in ("research-gates", "research-metrics", "research-oos"):
        html = research_dom["containers"][cid]
        positions = [html.index(name) for name in EXPECTED_ORDER]
        assert positions == sorted(positions), f"{cid} 没有按 覆盖组→组内 rank 排序"
    overview = research_dom["containers"]["research-overview"]
    assert overview.index("高覆盖组") < overview.index("中覆盖组") < overview.index("低覆盖组")
    positions = [overview.index(name) for name in EXPECTED_ORDER]
    assert positions == sorted(positions)


def test_research_js_dom_unavailable_cells_always_have_reason(research_dom):
    metrics = research_dom["containers"]["research-metrics"]
    row = next(chunk for chunk in metrics.split("<tr>") if "零覆盖丙" in chunk)
    assert row.count('class="unavailable"') == 15
    assert row.count("unavailable__reason") == 15
    assert "无样本外结果" in row

    oos = research_dom["containers"]["research-oos"]
    row = next(chunk for chunk in oos.split("<tr>") if "零覆盖丙" in chunk)
    cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
    assert len(cells) == 7
    for cell in cells[3:7]:
        assert "unavailable__reason" in cell, cell
    assert "无样本外结果" in cells[3]
    # 统一 helper 不应再产出没有原因的裸「不可得」
    all_html = "\n".join(research_dom["containers"].values())
    assert '<span class="unavailable">不可得</span>' not in all_html


def test_research_js_dom_zero_coverage_is_not_zero_score(research_dom):
    overview = research_dom["containers"]["research-overview"]
    card = next(chunk for chunk in overview.split('<div class="strategy-card">')
                if "零覆盖丙" in chunk)
    assert "strategy-card__score\">0" not in card
    assert "0 分" not in card
    assert "覆盖度为 0" in card
    assert "unavailable__reason" in card

    gates = research_dom["containers"]["research-gates"]
    start = gates.index('<td class="name">零覆盖丙</td>')
    row = gates[gates.rfind("<tr>", 0, start):gates.index("</tr>", start)]
    assert "覆盖度为 0" in row
    assert "不可得" in row


def test_research_js_dom_gate_headers_and_marks(research_dom):
    gates = research_dom["containers"]["research-gates"]
    for label in ("数据质量与时点", "样本外有经济意义", "不依赖单一年份/个股",
                  "参数扰动不翻转", "容量与换手可行", "无未解释异常"):
        assert label in gates
    assert ">data_q<" not in gates
    for label in ("通过", "未通过", "部分不可得", "不可得"):
        assert f'aria-label="{label}"' in gates

    # 高覆盖甲的 gates 是乱序传入的 —— 必须按 g.id 查，不能按位置。
    start = gates.index('<td class="name">高覆盖甲</td>')
    row = gates[gates.rfind("<tr>", 0, start):gates.index("</tr>", start)]
    labels = re.findall(r'class="gate-mark[^"]*"[^>]*aria-label="([^"]+)"', row)
    assert labels == ["通过", "未通过", "部分不可得", "不可得", "通过", "部分不可得"]


def test_research_js_dom_coverage_bar_uses_actual_coverage(research_dom):
    overview = research_dom["containers"]["research-overview"]
    card = next(chunk for chunk in overview.split('<div class="strategy-card">')
                if "高覆盖甲" in chunk)
    assert 'aria-label="覆盖率 75.0%"' in card
    assert 'aria-label="覆盖率 100.0%"' not in card


def test_research_js_dom_expand_updates_aria_expanded(research_dom):
    click = research_dom["click"]
    assert click is not None
    assert click["ariaBefore"] == "false"
    assert click["ariaAfter"] == "true"
    assert click["hiddenBefore"] is True
    assert click["hiddenAfter"] is False
    assert click["textAfter"] == "收起"
    gates = research_dom["containers"]["research-gates"]
    assert 'aria-expanded="false"' in gates
    assert 'aria-controls="dim-高覆盖甲"' in gates


def test_research_js_dom_error_state_is_escaped(tmp_path):
    rendered = _run_research_dom(tmp_path, mode="error")
    html = rendered["containers"]["research-overview"]
    assert "研究快照加载失败" in html
    assert "<img" not in html
    assert "&lt;img" in html


def test_flask_has_research_route(tmp_path):
    """有 /research 页面路由（不是只有导航链接）。"""
    from app import create_app

    app = create_app(db_path=str(tmp_path / "hs300.db"))
    resp = app.test_client().get("/research")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "策略研究" in html
    assert "js/research.js" in html
    assert 'aria-current="page"' in html
    assert 'id="research-overview"' in html


def test_research_api_reads_site_snapshot(tmp_path, monkeypatch):
    """Flask API 固定读模块所在仓库的 site/data/research.json，不受 cwd 影响。"""
    import app as app_module

    payload = {"schema_version": "1.0", "as_of_date": "2026-12-24", "strategies": []}
    snapshot = tmp_path / "module" / "site" / "data" / "research.json"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(app_module, "RESEARCH_SNAPSHOT_PATH", snapshot)
    decoy = tmp_path / "site" / "data" / "research.json"
    decoy.parent.mkdir(parents=True)
    decoy.write_text(json.dumps({"schema_version": "1.0", "decoy": True}),
                     encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    app = app_module.create_app(db_path=str(tmp_path / "hs300.db"))
    resp = app.test_client().get("/api/research")
    assert resp.status_code == 200
    assert resp.get_json() == payload


def test_research_api_missing_snapshot_returns_404_with_hint(tmp_path, monkeypatch):
    """快照没生成时 404 + 明确提示，不返回空壳。"""
    import app as app_module

    monkeypatch.setattr(app_module, "RESEARCH_SNAPSHOT_PATH",
                        tmp_path / "missing" / "research.json")
    monkeypatch.chdir(tmp_path)
    app = app_module.create_app(db_path=str(tmp_path / "hs300.db"))
    resp = app.test_client().get("/api/research")
    assert resp.status_code == 404
    error = resp.get_json()["error"]
    assert "研究快照未生成" in error
    assert "generate_research.py" in error


def test_research_static_page_renders_with_versioned_module():
    from export_json import _render_static_page

    html = _render_static_page("research.html", today="2026-12-24", year=2026)
    assert "策略研究" in html
    assert 'window.APP_MODE="static"' in html
    assert "static/js/research.js?v=" in html


def test_cache_bust_applies_to_double_quoted_import():
    from export_json import _cache_bust

    html = '<script type="module" src="static/js/briefing.js"></script>'
    out = _cache_bust(html, "abc123")
    assert 'static/js/briefing.js?v=abc123' in out


def test_cache_bust_applies_to_single_quoted_import():
    from export_json import _cache_bust

    html = "<script type='module' src='static/js/picks.js'></script>"
    out = _cache_bust(html, "abc123")
    assert "static/js/picks.js?v=abc123" in out


def test_research_js_dom_null_rank_renders_dash(tmp_path):
    """coverage==0 的 rank 现在是 null；页面不能把它显示成 "null"。"""
    payload = json.loads(json.dumps(_research_payload()))
    zero = next(s for s in payload["strategies"]
                if s["display_name"] == "零覆盖丙")
    zero["score"]["rank"] = None
    rendered = _run_research_dom(tmp_path, payload=payload)
    overview = rendered["containers"]["research-overview"]
    card = next(chunk for chunk in overview.split('<div class="strategy-card">')
                if "零覆盖丙" in chunk)
    assert "排名 —" in card
    assert "排名 null" not in card


def test_research_js_dom_ineligible_strategy_never_shows_rank(tmp_path):
    """spec §8.3 第 1 条：ineligible 的策略不得显示数字排名（旧产物也兜底）。"""
    payload = json.loads(json.dumps(_research_payload()))
    target = next(s for s in payload["strategies"]
                  if s["display_name"] == "高覆盖甲")
    assert target["score"]["rank"] == 1            # 旧产物里还带着数字 rank
    target["gate_summary"] = {"eligible": False, "fail": 1}
    rendered = _run_research_dom(tmp_path, payload=payload)
    overview = rendered["containers"]["research-overview"]
    card = next(chunk for chunk in overview.split('<div class="strategy-card">')
                if "高覆盖甲" in chunk)
    assert "排名 —" in card
    assert "排名 1" not in card
    # eligible 的兄弟策略仍然显示数字排名
    other = next(chunk for chunk in overview.split('<div class="strategy-card">')
                 if "高覆盖乙" in chunk)
    assert "排名 2" in other


def test_research_js_dom_cost_note_shown_when_cost_has_value(tmp_path):
    """spec：cost 有值时也必须看到「按当前费率回填历史」的口径说明。"""
    payload = json.loads(json.dumps(_research_payload()))
    target = next(s for s in payload["strategies"]
                  if s["display_name"] == "高覆盖甲")
    assert target["risk"]["cost"] is not None
    note = "按当前费率回填历史（已知近似）"
    target["risk"]["cost_note"] = note
    rendered = _run_research_dom(tmp_path, payload=payload)
    metrics = rendered["containers"]["research-metrics"]
    row = next(chunk for chunk in metrics.split("<tr>") if "高覆盖甲" in chunk)
    assert note in row
    assert 'class="metric-note"' in row


def test_research_js_dom_expanded_row_shows_caveat(tmp_path):
    """spec §13.4：基本面策略的样本外 caveat 必须出现在展开行里。"""
    payload = json.loads(json.dumps(_research_payload()))
    target = next(s for s in payload["strategies"]
                  if s["display_name"] == "高覆盖甲")
    note = "基本面因子为 2026-10-25 单日快照，准封存区间内未更新 ⇒ 样本外结论降级"
    target["caveats"] = [note]
    rendered = _run_research_dom(tmp_path, payload=payload)
    gates = rendered["containers"]["research-gates"]
    start = gates.index('id="dim-高覆盖甲"')
    # 展开行里先有一个内层维度表（也有 </tr>）⇒ 用下一条 dim-detail 做边界
    nxt = gates.find('<tr class="dim-detail"', start + 1)
    detail = gates[start:] if nxt == -1 else gates[start:nxt]
    assert note in detail
    assert "dim-detail__caveat" in detail


def test_research_js_dom_zero_coverage_ignores_numeric_total(tmp_path):
    """即使上游给了 0 分，coverage==0 也必须按不可得渲染（防御旧产物）。"""
    payload = json.loads(json.dumps(_research_payload()))
    zero = next(s for s in payload["strategies"]
                if s["display_name"] == "零覆盖丙")
    zero["score"]["total"] = 0.0
    rendered = _run_research_dom(tmp_path, payload=payload)
    overview = rendered["containers"]["research-overview"]
    card = next(chunk for chunk in overview.split('<div class="strategy-card">')
                if "零覆盖丙" in chunk)
    assert "覆盖度为 0" in card
    assert 'strategy-card__score">0' not in card


def test_research_js_dom_null_coverage_is_unavailable_not_zero(tmp_path):
    """coverage=null 是「缺值」，不能因为 Number(null)===0 被说成覆盖度为 0。"""
    payload = json.loads(json.dumps(_research_payload()))
    target = next(s for s in payload["strategies"]
                  if s["display_name"] == "高覆盖甲")
    target["score"]["coverage"] = None
    target["score"]["total"] = None
    rendered = _run_research_dom(tmp_path, payload=payload)
    overview = rendered["containers"]["research-overview"]
    card = next(chunk for chunk in overview.split('<div class="strategy-card">')
                if "高覆盖甲" in chunk)
    assert "覆盖度为 0" not in card
    assert "无可用评分结果" in card
    assert 'aria-label="覆盖率 不可得"' in card
    assert 'aria-label="覆盖率 0.0%"' not in card


def test_research_js_dom_fetches_api_endpoint_in_api_mode(tmp_path):
    rendered = _run_research_dom(tmp_path, payload=_research_payload(),
                                 app_mode="api", data_prefix="/mirror/")
    assert rendered["fetchCalls"] == ["/api/research"]


def test_research_js_dom_fetches_static_json_in_static_mode(tmp_path):
    rendered = _run_research_dom(tmp_path, payload=_research_payload(), app_mode="static")
    assert rendered["fetchCalls"] == ["data/research.json"]


def test_research_js_dom_fetches_static_json_with_data_prefix(tmp_path):
    rendered = _run_research_dom(tmp_path, payload=_research_payload(),
                                 app_mode="static", data_prefix="/mirror/")
    assert rendered["fetchCalls"] == ["/mirror/data/research.json"]


def test_research_flask_page_fetch_path_serves_200(tmp_path, monkeypatch):
    """Flask 页面的研究脚本按 APP_MODE=api 走 /api/research，且该地址真的 200。"""
    import app as app_module

    payload = _research_payload()
    snapshot = tmp_path / "module" / "site" / "data" / "research.json"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(app_module, "RESEARCH_SNAPSHOT_PATH", snapshot)
    monkeypatch.chdir(tmp_path)
    app = app_module.create_app(db_path=str(tmp_path / "hs300.db"))
    client = app.test_client()

    page = client.get("/research")
    assert page.status_code == 200
    assert 'window.APP_MODE="api"' in page.get_data(as_text=True)
    rendered = _run_research_dom(tmp_path, payload=payload, app_mode="api")
    assert rendered["fetchCalls"] == ["/api/research"]
    resp = client.get(rendered["fetchCalls"][0])
    assert resp.status_code == 200
    assert resp.get_json() == payload
    assert client.get("/data/research.json").status_code == 404


_TABLE_DOM_HARNESS = textwrap.dedent(
    r'''
    import { readFileSync } from 'node:fs';
    import { pathToFileURL } from 'node:url';

    const [groupsPath, tableJsPath] = process.argv.slice(2);
    const groups = JSON.parse(readFileSync(groupsPath, 'utf8'));
    const { renderPicksBoard } = await import(pathToFileURL(tableJsPath).href);

    const container = { innerHTML: '' };
    renderPicksBoard(container, groups, [], { key: null, dir: 1 }, '');
    process.stdout.write(JSON.stringify({ html: container.innerHTML }));
    '''
)


def _run_table_dom(tmp_path, groups):
    """pytest 里跑 node 假 DOM：直接 import table.js，看真实渲染出来的 HTML。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("环境没有 node，跳过 table.js 假 DOM 渲染测试")
    harness = tmp_path / "table_dom_harness.mjs"
    harness.write_text(_TABLE_DOM_HARNESS, encoding="utf-8")
    groups_path = tmp_path / "table_groups.json"
    groups_path.write_text(json.dumps(groups, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [node, str(harness), str(groups_path),
         str(ROOT / "static" / "js" / "table.js")],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, f"node 假 DOM 渲染失败：\n{result.stderr}"
    return json.loads(result.stdout)["html"]


def _table_row(code, name="测试"):
    return {
        "code": code,
        "name": name,
        "strategy": "测试策略",
        "buy": 10.0,
        "stop": 9.0,
        "target": 12.0,
        "day_pct": 1.0,
        "ret_pct": None,
        "score": 1.0,
    }


def test_table_js_renders_high_win_rate_group(tmp_path):
    """「高胜率」组（280/315 个导出文件含它）以前被硬编码 kind 白名单挡住。"""
    html = _run_table_dom(tmp_path, {"高胜率": [_table_row("600000")]})
    assert '<h2 class="group__title">高胜率</h2>' in html
    assert "600000" in html


def test_table_js_renders_groups_in_legacy_order_then_unknown(tmp_path):
    groups = {
        "高胜率": [_table_row("600005")],
        "多因子": [_table_row("600004")],
        "信号策略": [_table_row("600003")],
        "买入信号": [_table_row("600002")],
        "均线": [_table_row("600001")],
        "未知板块": [_table_row("600006")],
    }
    html = _run_table_dom(tmp_path, groups)
    titles = re.findall(r'<h2 class="group__title">(.*?)</h2>', html)
    assert titles == ["均线", "买入信号", "信号策略", "多因子", "高胜率", "未知板块"]


def test_table_js_empty_groups_shows_empty_state(tmp_path):
    html = _run_table_dom(tmp_path, {})
    assert "该日期暂无选股数据" in html


def test_cb_page_has_status_element():
    """cb.html 没有 #status ⇒ dom.js 的 setStatus 静默 return ⇒ 错误被吞。"""
    cb = (ROOT / "templates" / "cb.html").read_text(encoding="utf-8")
    assert 'id="status"' in cb
