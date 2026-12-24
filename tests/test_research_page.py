"""research 页的模板与渲染。"""
import math
import re
from pathlib import Path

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
