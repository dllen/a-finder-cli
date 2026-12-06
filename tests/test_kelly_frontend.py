"""凯利展示层的前端回归保护。

背景：前端 JS 语法错误会**静默**让整页无内容（模块不执行，只有控制台报错），
所以改完必须在 node 里过一遍语法检查；样式/模板的关键钩子也要锁死。
"""

import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

ROOT = Path(__file__).resolve().parents[1]
PICKS_JS = ROOT / "static" / "js" / "picks.js"
APP_CSS = ROOT / "static" / "css" / "app.css"
PICKS_HTML = ROOT / "templates" / "picks.html"


class TestPicksJsSyntax:
    def test_picks_js_parses(self):
        """node --check：模块语法必须合法，否则整页静默空白。"""
        node = shutil.which("node")
        if node is None:
            pytest.skip("没装 node，跳过语法检查")
        src = PICKS_JS.read_text(encoding="utf-8")
        proc = subprocess.run(
            [node, "--input-type=module", "--check"],
            input=src, capture_output=True, text=True,
        )
        assert proc.returncode == 0, proc.stderr


class TestStabilityBadge:
    def test_badge_helper_defined(self):
        src = PICKS_JS.read_text(encoding="utf-8")
        assert "function stabilityBadge" in src

    def test_badge_states_mapped(self):
        """三态：样本不足 / 稳定 / 不稳定。"""
        src = PICKS_JS.read_text(encoding="utf-8")
        assert "样本不足" in src
        assert "稳定" in src
        assert "不稳定" in src
        assert "enough_samples" in src
        assert ".stable" in src

    def test_badge_classes_have_styles(self):
        css = APP_CSS.read_text(encoding="utf-8")
        for cls in (".badge--ok", ".badge--warn", ".badge--muted"):
            assert cls in css, "缺少样式 " + cls


class TestStatsTableColumns:
    def test_new_columns_present(self):
        src = PICKS_JS.read_text(encoding="utf-8")
        assert "f*" in src
        assert "建议止损%" in src
        assert "稳定性" in src

    def test_kelly_field_consumed(self):
        src = PICKS_JS.read_text(encoding="utf-8")
        assert "r.kelly" in src
        assert "implied_stop" in src

    def test_missing_kelly_renders_dash(self):
        """没有 kelly 数据时显示 — 而不是崩。"""
        src = PICKS_JS.read_text(encoding="utf-8")
        assert "r.kelly || null" in src
        assert "'—'" in src or '"—"' in src


class TestDisclaimer:
    def test_section_note_warns_not_for_position_sizing(self):
        """页面必须写明 f* 不用于决定实际仓位（规格 §4.1）。"""
        html = PICKS_HTML.read_text(encoding="utf-8")
        assert "不用于决定实际仓位" in html
        assert "凯利" in html
