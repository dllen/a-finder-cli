"""research 页的模板与渲染。"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_template_exists():
    assert (ROOT / "templates" / "research.html").exists()


def test_nav_has_research_link():
    nav = (ROOT / "templates" / "components" / "nav.html").read_text(encoding="utf-8")
    assert 'data-nav="research"' in nav
    assert "/research" in nav


def test_base_includes_research_css():
    base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    assert "css/research.css" in base


def test_tokens_have_state_colors():
    """状态色必须独立 —— 不能复用涨跌色（tokens.css 把涨绑在 --color-bad 上）。"""
    css = (ROOT / "static" / "css" / "tokens.css").read_text(encoding="utf-8")
    for name in ("--color-state-active", "--color-state-paper",
                 "--color-state-rejected", "--color-state-degraded"):
        assert name in css, f"缺状态色 token {name}"
