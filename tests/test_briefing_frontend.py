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
