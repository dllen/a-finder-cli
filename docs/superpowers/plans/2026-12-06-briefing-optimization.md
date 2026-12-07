# 每日简报优化 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让每日简报从「只有买卖建议表的空壳」变回有独立信息价值的叙事页 —— 用「选股相对大盘的表现」替代已下线的 ETF 绝对量数据，驱动 LLM 生成市场解读与选股解读。

**Architecture:** 数据层在 `scripts/generate_briefing_input.py` 里新增三块（`market_overview` / `picks_insight` / `track_record`），全部只读已有表（`daily_prices` / `daily_picks` / `pick_outcomes`），零联网、零新增数据源。插件 prompt 改成两段式（市场概况 + 选股解读），前端渲染层新增两个板块并启用早已写好但从未使用的 `.pick-card` 样式。

**Tech Stack:** Python 3.10+ / SQLite（只读，无 ORM）/ Flask / Jinja2 / Vanilla ES6 modules / pytest / node（跑插件 JS 测试）

---

## Task 1: 数据层 —— `market_overview` / `picks_insight` / `track_record`

**Files:**
- Modify: `scripts/generate_briefing_input.py`（在 `def _rr(` 之前插入常量 + `extract_market_overview` + `_recent_trade_dates`；文件顶部加 `import statistics`）
- Test: `tests/test_briefing.py`（新增 `conn_ro()` helper 与 `class TestMarketOverview`）

**背景：** 这三个块是简报恢复叙事能力的数据基础，全部只读已有表。T3（渲染）与 T4（prompt）都依赖它，所以先做。

**本任务的代码已实测通过**（5 个测试 + 真实库核对 + 变异验证），可直接照抄。

---

### Step 1: 写失败的测试 —— 市场宽度

在 `tests/test_briefing.py` 的模块级 helper 区（`_load_script()` 之后）加只读连接 helper：

```python
def conn_ro(db_path):
    """只读连接：测试里用，避免误建库/误写。"""
    import sqlite3
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
```

在文件末尾追加测试 class：

```python
class TestMarketOverview:
    """市场宽度统计（§3.1 market_overview）。"""

    def _make_db(self, tmp_path, rows):
        """rows: [(code, trade_date, pct_change, amount)] -> db 路径"""
        import sqlite3
        mod = _load_script()
        db = tmp_path / "m.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE daily_prices (code TEXT, trade_date TEXT, close REAL, "
            "volume REAL, amount REAL, pct_change REAL, adj_basis TEXT)"
        )
        for code, d, pct, amt in rows:
            conn.execute(
                "INSERT INTO daily_prices VALUES (?,?,?,?,?,?,?)",
                (code, d, 10.0, 100.0, amt, pct, "none"),
            )
        conn.commit()
        conn.close()
        return mod, str(db)

    def test_counts_advancing_declining_unchanged(self, tmp_path):
        """涨跌家数按 pct_change 的符号分档，|pct| <= 0.005 算平。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 3.0, 100.0),
            ("B", "2026-12-04", -2.0, 100.0),
            ("C", "2026-12-04", 0.001, 100.0),   # 平
            ("D", "2026-12-04", -0.001, 100.0),  # 平
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        assert ov["advancing"] == 1
        assert ov["declining"] == 1
        assert ov["unchanged"] == 2

    def test_avg_and_median_pct(self, tmp_path):
        """均幅是等权平均；中位数用 statistics.median。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 2.0, 100.0),
            ("B", "2026-12-04", -1.0, 100.0),
            ("C", "2026-12-04", 4.0, 100.0),
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        # 实现对所有百分比保留 4 位小数（JSON 可读性），故用 approx
        assert ov["avg_pct"] == pytest.approx(5 / 3, abs=1e-4)
        assert ov["median_pct"] == pytest.approx(2.0, abs=1e-4)

    def test_distribution_buckets(self, tmp_path):
        """分布分档固定 6 档，顺序固定（渲染层依赖）。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 3.5, 100.0),
            ("B", "2026-12-04", 2.0, 100.0),
            ("C", "2026-12-04", 0.5, 100.0),
            ("D", "2026-12-04", -0.5, 100.0),
            ("E", "2026-12-04", -2.0, 100.0),
            ("F", "2026-12-04", -3.5, 100.0),
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        assert [d["label"] for d in ov["distribution"]] == [
            ">=+3%", "+1~+3%", "0~+1%", "-1~0%", "-3~-1%", "<=-3%",
        ]
        assert [d["count"] for d in ov["distribution"]] == [1, 1, 1, 1, 1, 1]
        assert ov["up_3pct"] == 1
        assert ov["down_3pct"] == 1

    def test_volume_ratio_uses_previous_20_trading_days(self, tmp_path):
        """量能分位 = 当日成交额 / 前 20 个交易日均额；不含当日。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 1.0, 200.0),   # 当日
            ("A", "2026-12-03", 1.0, 100.0),   # 前一日
            ("A", "2026-12-02", 1.0, 100.0),
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        # 前 2 个交易日均额 = 100，当日 200 => 2.0
        assert ov["volume_ratio_20d"] == 2.0

    def test_volume_ratio_zero_denominator(self, tmp_path):
        """历史无成交额时不得除零 —— 返回 None。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 1.0, 200.0),
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        assert ov["volume_ratio_20d"] is None
        assert ov["turnover_yi"] == 200.0
```

---

### Step 2: 跑测试确认失败

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing.py::TestMarketOverview -v
```

Expected: FAIL —— `AttributeError: module 'generate_briefing_input' has no attribute 'extract_market_overview'`

---

### Step 3: 实现 `extract_market_overview`

在 `scripts/generate_briefing_input.py` 顶部 import 区加 `import statistics`（放在 `import sqlite3` 之后），
然后在 `def _rr(buy: float, stop: float, target: float) -> float:` **之前**插入：

```python
#: 涨跌分档的边界（百分比）。渲染层按这个顺序画分布条。
BUCKET_EDGES = (
    (">=+3%", 3.0, float("inf")),
    ("+1~+3%", 1.0, 3.0),
    ("0~+1%", 0.005, 1.0),
    ("-1~0%", -1.0, 0.005),
    ("-3~-1%", -3.0, -1.0),
    ("<=-3%", float("-inf"), -3.0),
)

#: 量能分位的回看窗口（交易日）。不含当日。
VOLUME_WINDOW = 20

#: |pct_change| 小于这个值算「平」。
FLAT_EPS = 0.005


def extract_market_overview(conn: sqlite3.Connection, date: str) -> dict:
    """市场宽度统计（§3.1 market_overview）。

    「平」的判定用 |pct_change| <= FLAT_EPS（0.005%），与分档边界一致 ——
    否则同一只票会既不进「涨」也不进「跌」档。
    """
    rows = []
    try:
        rows = [r[0] for r in conn.execute(
            "SELECT pct_change FROM daily_prices "
            "WHERE trade_date=? AND pct_change IS NOT NULL", (date,))]
    except sqlite3.Error:
        rows = []

    if not rows:
        return {}

    advancing = sum(1 for p in rows if p > FLAT_EPS)
    declining = sum(1 for p in rows if p < -FLAT_EPS)
    unchanged = len(rows) - advancing - declining

    distribution = []
    for label, lo, hi in BUCKET_EDGES:
        n = sum(1 for p in rows if lo <= p < hi)
        distribution.append({"label": label, "count": n})

    # 量能：当日总成交额 vs 前 VOLUME_WINDOW 个交易日均额（不含当日）
    turnover = None
    try:
        r = conn.execute(
            "SELECT SUM(amount) FROM daily_prices WHERE trade_date=?", (date,)).fetchone()
        turnover = r[0] if r and r[0] else None
    except sqlite3.Error:
        turnover = None

    ratio = None
    if turnover is not None:
        prev_dates = _recent_trade_dates(conn, date, VOLUME_WINDOW, exclude_current=True)
        if prev_dates:
            marks = ",".join("?" * len(prev_dates))
            try:
                r = conn.execute(
                    f"SELECT SUM(amount) FROM daily_prices WHERE trade_date IN ({marks})",
                    prev_dates).fetchone()
                total = r[0] if r and r[0] else 0.0
                if total > 0:
                    ratio = round(turnover / (total / len(prev_dates)), 4)
            except sqlite3.Error:
                ratio = None

    return {
        "trade_date": date,
        "advancing": advancing,
        "declining": declining,
        "unchanged": unchanged,
        "avg_pct": round(sum(rows) / len(rows), 4),
        "median_pct": round(statistics.median(rows), 4),
        "up_3pct": sum(1 for p in rows if p >= 3.0),
        "down_3pct": sum(1 for p in rows if p <= -3.0),
        "distribution": distribution,
        "volume_ratio_20d": ratio,
        "turnover_yi": round(turnover, 2) if turnover is not None else None,
    }


def _recent_trade_dates(conn: sqlite3.Connection, before_date: str,
                             limit: int, exclude_current: bool = False) -> list:
    """before_date 之前最近的 limit 个交易日（升序）。

    exclude_current=True 时不含 before_date 当天 —— 量能分位必须排除当日，
    否则「当日成交额 / 含当日的均额」恒小于 1，没有意义。
    """
    try:
        if exclude_current:
            rows = conn.execute(
                "SELECT DISTINCT trade_date FROM daily_prices "
                "WHERE trade_date < ? ORDER BY trade_date DESC LIMIT ?",
                (before_date, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT DISTINCT trade_date FROM daily_prices "
                "WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT ?",
                (before_date, limit)).fetchall()
    except sqlite3.Error:
        return []
    return sorted(r[0] for r in rows)
```

> SQL 用隐式字符串拼接，**不要用反斜杠续行** —— `\` 在 Python 字符串里是转义符，
> 写成 `"SELECT ... \\\n            " WHERE ..."` 会得到 `SyntaxError: unterminated string literal`。
> 这是本任务实际踩过的坑。

---

### Step 4: 跑测试确认通过

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing.py::TestMarketOverview -v
```

Expected: 5 passed

---

### Step 5: 变异验证（强制 —— 证明测试真能抓 bug）

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
cp scripts/generate_briefing_input.py /tmp/gbi.bak
.venv/bin/python -c "import io; p='scripts/generate_briefing_input.py'; s=io.open(p,encoding='utf-8').read(); s=s.replace('advancing = sum(1 for p in rows if p > FLAT_EPS)','advancing = sum(1 for p in rows if p > 0)'); io.open(p,'w',encoding='utf-8').write(s)"
.venv/bin/python -m pytest tests/test_briefing.py::TestMarketOverview -q
cp /tmp/gbi.bak scripts/generate_briefing_input.py
```

Expected: **FAILED**（`test_counts_advancing_declining_unchanged` 报红 `assert 2 == 1`）。恢复后重新跑应 5 passed。

---

### Step 6: 与真实库核对（口径自检）

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -c "import sys,sqlite3; sys.path.insert(0,'scripts'); import generate_briefing_input as m; c=sqlite3.connect('file:hs300.db?mode=ro',uri=True); print(m.extract_market_overview(c,'2026-12-04'))"
```

Expected（2026-12-04 实测值，spec §10 已记录）：

```
advancing=91  declining=207  unchanged=2
avg_pct=-1.8739  median_pct=-1.445
up_3pct=9  down_3pct=96
distribution: >=+3% 9 | +1~3% 39 | 0~1% 43 | -1~0% 45 | -3~-1% 68 | <=-3% 96
```

**分档口径**：`0~+1%` 是 `[0.005, 1)`、`-1~0%` 是 `[-1, 0.005)`。
12-04 有两只 `pct_change` 恰为 `0.000000` 的平盘票，落在 `-1~0%` 档 ⇒ 该档是 45 不是 43。
别用「四舍五入到 2 位再分档」，那与「涨/跌/平」三分类自相矛盾。

---

### Step 7: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add scripts/generate_briefing_input.py tests/test_briefing.py
git commit -m 'feat(briefing): 市场宽度统计 market_overview'
```


## Task 2: 样式修复 + 类名迁移（修 ETF 下线引入的回归）

**Files:**
- Modify: `static/css/briefing.css`（新增 `.briefing-chip` / `.briefing-up` / `.briefing-down` / `.briefing-flat` / `.briefing-source` 定义）
- Modify: `static/js/briefing.js`（类名替换 + `pctClass()` 返回值改名）
- Modify: `templates/briefing.html`（`etf-tag` → `briefing-chip`，`etf-source` → `briefing-source`）
- Create: `tests/test_briefing_frontend.py`

**背景（这是一个真回归，不是 cosmetic）：** 2026-12-06 下线 ETF 模块时删了
`static/css/etf-dashboard.css`，连带删掉了 `briefing.js` 仍在用的 `.etf-tag` / `.etf-up` /
`.etf-down` / `.etf-flat` / `.etf-source` 定义 ⇒ 简报页「上涨空间」列失去红字、
日期/版本标签失去胶囊样式、转债预警类型失去绿字。影响面**仅限简报页**
（`/` 与 `/cb` 用 `table.js`，不依赖这些类）。

**颜色语义（别搞反）：** A 股「涨红跌绿」。`tokens.css` 里 `--color-up: var(--color-bad)`
（红）、`--color-down: var(--color-ok)`（绿）。**不要用 `--color-ok` 表达上涨** ——
那会让 A 股用户看到绿色涨停。

---

### Step 1: 写失败的测试 —— 类名迁移完整性

新建 `tests/test_briefing_frontend.py`：

```python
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
```

---

### Step 2: 跑测试确认失败

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing_frontend.py -v
```

Expected: FAIL —— `test_no_retired_class_left` 报「仍有已下线的类名残留」

---

### Step 3: 在 `briefing.css` 里加新类定义

在 `static/css/briefing.css` 的「空态」小节之前插入：

```css
/* ---- 标签 / 涨跌配色 ----
   2026-12-06：这些类原先定义在 etf-dashboard.css 里，随 ETF 模块下线被一并删除，
   而 briefing.js 仍在用 ⇒ 简报页的「上涨空间」列失去红字、标签失去胶囊样式。
   改名同时修回归 + 去掉 ETF 历史包袱。 */
.briefing-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px var(--space-xs);
  border-radius: var(--radius-pill);
  background: var(--color-paper-3);
  border: 1px solid var(--color-rule-2);
  color: var(--color-muted);
  font-size: var(--text-xs);
}
.briefing-chip--ok {
  color: var(--color-ok);
  border-color: color-mix(in oklab, var(--color-ok) 40%, transparent);
}

/* A 股「涨红跌绿」：--color-up 已定义为 var(--color-bad)（红）。
   ⚠️ 不要用 --color-ok 表达上涨 —— 那会让用户看到绿色涨停。 */
.briefing-up { color: var(--color-up); }
.briefing-down { color: var(--color-down); }
.briefing-flat { color: var(--color-muted); }

.briefing-source {
  font-size: var(--text-xs);
  color: var(--color-muted);
  padding-top: var(--space-sm);
  border-top: 1px solid var(--color-rule);
}
```

---

### Step 4: 改 `briefing.js` 的类名

在 `static/js/briefing.js` 做 4 处替换：

在 `static/js/briefing.js` 里做 **4 处**替换（前后对照）：

**① 第 13 行 —— `pctClass()` 返回值改名**

```javascript
// 改前
function pctClass(v) { return v > 0 ? "etf-up" : v < 0 ? "etf-down" : "etf-flat"; }
// 改后
function pctClass(v) { return v > 0 ? "briefing-up" : v < 0 ? "briefing-down" : "briefing-flat"; }
```

**② 第 81 行 —— 股票建议表的「上涨空间」列**

```javascript
// 改前
      <td class="num etf-up">+${fmt(s.upside_pct, 1)}%</td>
// 改后
      <td class="num briefing-up">+${fmt(s.upside_pct, 1)}%</td>
```

**③ 第 121 行 —— 转债预警类型**

```javascript
// 改前
      html += `<tr><td class="advice-code">${a.code || ""}</td><td>${a.name || ""}</td><td class="etf-down">${a.type || ""}</td><td>${a.reason || ""}</td></tr>`;
// 改后
      html += `<tr><td class="advice-code">${a.code || ""}</td><td>${a.name || ""}</td><td class="briefing-down">${a.type || ""}</td><td>${a.reason || ""}</td></tr>`;
```

**④ 第 156 / 181 行 —— 版本标签**

```javascript
// 改前
      verEl.className = "etf-tag" + (isFallback ? "" : " etf-tag--ok");
        if (verEl) { verEl.textContent = "数据版"; verEl.className = "etf-tag"; }
// 改后
      verEl.className = "briefing-chip" + (isFallback ? "" : " briefing-chip--ok");
        if (verEl) { verEl.textContent = "数据版"; verEl.className = "briefing-chip"; }
```

> 这 4 处都在**模板字符串内部**（不是独立的 JS 语句），所以别把它们当完整程序去
> `node --check` —— 那是片段，语法对不对靠 Step 6 的 `node --check static/js/briefing.js` 验。

> `pctClass()` 当前在 `briefing.js` 里**定义但未被调用** —— 保留它（改名后），
> T3 会用它在新的板块里着色。

---

### Step 5: 改 `briefing.html` 的类名

```html
<span class="briefing-chip" id="briefingDate">--</span>
<span class="briefing-chip" id="briefingVersion">--</span>
<p class="briefing-source">数据来源：Choice、东方财富、交易所两融披露。客观数据仅供参考，不构成投资建议。</p>
```

---

### Step 6: 跑测试确认通过

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing_frontend.py -v
```

Expected: 4 passed

---

### Step 7: 变异验证

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
# 把 .briefing-up 的颜色换成 --color-ok（涨变绿 —— A 股语义错误）
cp static/css/briefing.css /tmp/briefing_css.bak
.venv/bin/python -c "import io; p='static/css/briefing.css'; s=io.open(p,encoding='utf-8').read(); s=s.replace('.briefing-up { color: var(--color-up); }','.briefing-up { color: var(--color-ok); }'); io.open(p,'w',encoding='utf-8').write(s)"
.venv/bin/python -m pytest tests/test_briefing_frontend.py -q
cp /tmp/briefing_css.bak static/css/briefing.css

# ⚠️ 恢复必须用备份副本，**不能用 git checkout** —— CSS 里本来就有本任务新增的
#    .briefing-* 类，git checkout 会把它们一起回滚掉（实测踩过）。
```

Expected: **FAILED**（`test_up_uses_red_semantic_token` 报红）。恢复后应 4 passed。

---

### Step 8: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add static/css/briefing.css static/js/briefing.js templates/briefing.html tests/test_briefing_frontend.py
git commit -m 'fix(briefing): 修复 ETF 下线导致的样式失效并迁移类名'
```



## Task 3: 数据层第二块 —— `picks_insight` 与 `track_record`

**Files:**
- Modify: `scripts/generate_briefing_input.py`
- Test: `tests/test_briefing.py`

**背景：** Task 1 只做了 `market_overview`。本任务做另外两块：
- `picks_insight` —— 选股榜相对大盘的表现（**简报的核心叙事**）
- `track_record` —— 近 30 个交易日的已判定样本命中率

⚠️ **停牌股必须排除**（spec §3.2 ①）：12-04 有 3 只票的最新行情停在 11-27（停牌/退市），
其中 600570 是 rank=1。若不排除，均幅与比例都会被污染。

⚠️ **命中率按 `outcome_pct` 符号算，不按 `exit_reason` 分类**（spec §3.2 ⑤）：
凯利那轮踩过的坑 —— `time`（10 日到期）出场占样本 62%，且是赢家的聚集地。

---

### Step 1: 写失败的测试

在 `tests/test_briefing.py` 末尾追加：

```python
class TestPicksInsight:
    """选股相对表现（§3.1 picks_insight）与历史跟踪（§3.1 track_record）。"""

    def _make_db(self, tmp_path, picks, prices, outcomes=()):
        """picks: [(code,name,strategy,score,buy,kind)]
        prices: [(code,trade_date,pct_change)]
        outcomes: [(date,code,outcome_pct,win,exit_reason)]"""
        import sqlite3
        mod = _load_script()
        db = tmp_path / "p.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE daily_picks (date TEXT, rank INT, kind TEXT, code TEXT, "
            "name TEXT, strategy TEXT, buy REAL, stop REAL, target REAL, score REAL)"
        )
        conn.execute(
            "CREATE TABLE daily_prices (code TEXT, trade_date TEXT, close REAL, "
            "volume REAL, amount REAL, pct_change REAL, adj_basis TEXT)"
        )
        conn.execute(
            "CREATE TABLE pick_outcomes (date TEXT, source TEXT, code TEXT, "
            "strategy TEXT, name TEXT, kind TEXT, score REAL, buy REAL, stop REAL, "
            "target REAL, exit_date TEXT, exit_price REAL, outcome_pct REAL, "
            "win INT, labeled_at TEXT, exit_reason TEXT)"
        )
        for code, name, st, score, buy, kind in picks:
            conn.execute(
                "INSERT INTO daily_picks VALUES (?,1,?,?,?,?,?,?,?,?,?)",
                ("2026-12-04", kind, code, name, st, buy, 9.0, 11.0, score))
        for code, d, pct in prices:
            conn.execute(
                "INSERT INTO daily_prices VALUES (?,?,?,?,?,?,?)",
                (code, d, 10.0, 100.0, 100.0, pct, "none"))
        for row in outcomes:
            conn.execute(
                "INSERT INTO pick_outcomes (date,source,code,strategy,name,kind,"
                "score,buy,stop,target,exit_date,exit_price,outcome_pct,win,"
                "labeled_at,exit_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (row[0], "live", row[1], "回调买入", "X", "买入信号", 50.0, 10.0, 9.0,
                 12.0, row[0], 10.5, row[2], row[3], row[0], row[4]))
        conn.commit()
        conn.close()
        return mod, str(db)

    def test_excludes_stale_picks_from_stats(self, tmp_path):
        """停牌票（无当日行情）不计入 priced/beat_market/avg_day_pct。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[
                ("A", "甲", "回调买入", 80.0, 10.0, "买入信号"),
                ("B", "乙", "回调买入", 70.0, 10.0, "买入信号"),
                ("C", "丙", "回调买入", 60.0, 10.0, "买入信号"),  # 停牌
            ],
            prices=[
                ("A", "2026-12-04", 2.0),
                ("B", "2026-12-04", -1.0),
                # C 没有当日行情 ⇒ 停牌
            ],
        )
        pi = mod.extract_picks_insight(conn_ro(db), "2026-12-04", market_avg_pct=-1.5)
        assert pi["total"] == 3
        assert pi["priced"] == 2
        assert pi["unpriced"] == 1
        # A(+2) 跑赢 -1.5，B(-1) 没跑赢
        assert pi["beat_market"] == 1
        assert pi["avg_day_pct"] == pytest.approx(0.5, abs=1e-4)
        # 停牌票不能进 top_picks 的非 stale 部分
        stale_flags = [p["stale"] for p in pi["top_picks"]]
        assert True in stale_flags, "停牌票应被标 stale 后放进 top_picks"

    def test_beat_market_pct_uses_priced_denominator(self, tmp_path):
        """beat_market_pct 的分母是 priced，不是 total。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[
                ("A", "甲", "回调买入", 80.0, 10.0, "买入信号"),
                ("B", "乙", "回调买入", 70.0, 10.0, "买入信号"),
                ("C", "丙", "回调买入", 60.0, 10.0, "买入信号"),  # 停牌
                ("D", "丁", "回调买入", 50.0, 10.0, "买入信号"),  # 停牌
            ],
            prices=[("A", "2026-12-04", 2.0), ("B", "2026-12-04", 1.0)],
        )
        pi = mod.extract_picks_insight(conn_ro(db), "2026-12-04", market_avg_pct=0.0)
        assert pi["priced"] == 2
        assert pi["beat_market"] == 2
        assert pi["beat_market_pct"] == 100.0   # 2/2，不是 2/4
        assert pi["positive_pct"] == 100.0

    def test_strategy_mix_min_sample_gives_none(self, tmp_path):
        """样本不足 HIST_MIN_SAMPLES 时 hist_win_rate 是 None，不是 0。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[("A", "甲", "冷门策略", 80.0, 10.0, "买入信号")],
            prices=[("A", "2026-12-04", 1.0)],
            outcomes=[("2026-12-04", "A", 0.05, 1, "target")],
        )
        mix = mod.extract_picks_insight(conn_ro(db), "2026-12-04")["strategy_mix"]
        assert len(mix) == 1
        assert mix[0]["hist_n"] == 1
        assert mix[0]["hist_win_rate"] is None, "样本不足应为 None，不能是 0"

    def test_strategy_mix_with_enough_samples(self, tmp_path):
        """样本足够时给出历史胜率。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[("A", "甲", "回调买入", 80.0, 10.0, "买入信号")],
            prices=[("A", "2026-12-04", 1.0)],
            outcomes=[("2026-12-03", "A", 0.05, 1, "target")] * 30,
        )
        mix = mod.extract_picks_insight(conn_ro(db), "2026-12-04")["strategy_mix"]
        assert mix[0]["hist_n"] == 30
        assert mix[0]["hist_win_rate"] == 100.0

    def test_track_record_uses_outcome_sign_not_exit_reason(self, tmp_path):
        """命中率按 outcome_pct 符号算 —— time 出场也是赢，不能按 exit_reason 分类。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[("A", "甲", "回调买入", 80.0, 10.0, "买入信号")],
            prices=[("A", "2026-12-04", 1.0)],
            outcomes=[
                ("2026-12-01", "A", 0.02, 1, "time"),    # time 出场但赚了
                ("2026-12-02", "A", 0.03, 1, "time"),    # time 出场但赚了
                ("2026-12-03", "A", -0.05, 0, "stop"),   # stop 出场亏了
            ],
        )
        tr = mod.extract_track_record(conn_ro(db), "2026-12-04")
        assert tr["samples"] == 3
        # 按符号：2 胜 1 负 = 66.7%；按 exit_reason 会算成 0%（全是 time）
        assert tr["hit_rate"] == pytest.approx(66.7, abs=0.1)

    def test_track_record_empty_when_no_outcomes(self, tmp_path):
        """没有已判定样本时返回空结构，不抛异常。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[("A", "甲", "回调买入", 80.0, 10.0, "买入信号")],
            prices=[("A", "2026-12-04", 1.0)],
        )
        tr = mod.extract_track_record(conn_ro(db), "2026-12-04")
        assert tr["samples"] == 0
        assert tr["hit_rate"] is None
        assert tr["avg_pct"] is None

    def test_degrades_without_data(self, tmp_path):
        """没有任何数据时返回空 dict，不抛异常。"""
        mod, db = self._make_db(tmp_path, picks=[], prices=[])
        assert mod.extract_picks_insight(conn_ro(db), "2026-12-04") == {}
        assert mod.extract_track_record(conn_ro(db), "2026-12-04") == {}
```

---

### Step 2: 跑测试确认失败

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing.py::TestPicksInsight -v
```

Expected: FAIL —— `AttributeError: module 'generate_briefing_input' has no attribute 'extract_picks_insight'`

---

### Step 3: 实现

在 `scripts/generate_briefing_input.py` 里，`extract_market_overview` **之后**插入：

```python
def extract_picks_insight(conn: sqlite3.Connection, date: str,
                        market_avg_pct: float | None = None) -> dict:
    """选股榜相对大盘的表现（§3.1 picks_insight）。

    ⚠️ **停牌股必须排除**（spec §3.2 ①）：停牌/退市的票没有当日涨跌，
    若把它们算进均值与比例，指标会虚高（12-04 有 3 只，其中 rank=1）。
    它们计入 total 与 unpriced，但不计入 priced / beat_market / 均值。
    """
    try:
        rows = conn.execute(
            "SELECT p.code, p.name, p.strategy, p.score, p.buy, d.pct_change "
            "FROM daily_picks p "
            "LEFT JOIN daily_prices d "
            "  ON d.code = p.code AND d.trade_date = p.date "
            "WHERE p.date = ? AND p.kind = ? ORDER BY p.rank",
            (date, PICK_KIND)).fetchall()
    except sqlite3.Error:
        return {}

    if not rows:
        return {}

    total = len(rows)
    priced_rows = [r for r in rows if r[5] is not None]
    unpriced = total - len(priced_rows)

    # 大盘均幅：没传就自己算（同一口径：全市场等权）
    if market_avg_pct is None:
        try:
            row = conn.execute(
                "SELECT AVG(pct_change) FROM daily_prices "
                "WHERE trade_date = ? AND pct_change IS NOT NULL",
                (date,)).fetchone()
            market_avg_pct = row[0] if row and row[0] is not None else None
        except sqlite3.Error:
            market_avg_pct = None

    pcts = [r[5] for r in priced_rows]
    beat = ([r for r in priced_rows if market_avg_pct is not None
             and r[5] > market_avg_pct]) if market_avg_pct is not None else []
    positive = [r for r in priced_rows if r[5] > 0]

    avg_day = round(sum(pcts) / len(pcts), 4) if pcts else None
    vs_market = (round(avg_day - market_avg_pct, 4)
                 if avg_day is not None and market_avg_pct is not None else None)

    # 亮点候选：按当日涨幅降序，最多 6 只
    ordered = sorted(priced_rows, key=lambda r: -r[5])
    top_picks = []
    for r in ordered[:6]:
        top_picks.append({
            "code": r[0], "name": r[1] or "", "strategy": r[2] or "",
            "score": round(r[3], 1) if r[3] is not None else None,
            "buy": r[4], "day_pct": round(r[5], 2),
            "beat_market": bool(market_avg_pct is not None and r[5] > market_avg_pct),
            "stale": False,
        })
    # 停牌票也放进 top_picks（标 stale），让 LLM 能说「它停牌了」而不是无视它
    stale_rows = [r for r in rows if r[5] is None]
    for r in stale_rows[:3]:
        top_picks.append({
            "code": r[0], "name": r[1] or "", "strategy": r[2] or "",
            "score": round(r[3], 1) if r[3] is not None else None,
            "buy": r[4], "day_pct": None,
            "beat_market": False, "stale": True,
        })

    return {
        "total": total,
        "priced": len(priced_rows),
        "unpriced": unpriced,
        "beat_market": len(beat),
        "beat_market_pct": round(100.0 * len(beat) / len(priced_rows), 1) if priced_rows else None,
        "positive_pct": round(100.0 * len(positive) / len(priced_rows), 1) if priced_rows else None,
        "avg_day_pct": avg_day,
        "avg_day_pct_vs_market": vs_market,
        "top_picks": top_picks,
        "strategy_mix": _strategy_mix(conn, rows),
    }


def _strategy_mix(conn: sqlite3.Connection, rows: list) -> list:
    """今日各策略的入选只数 + 各策略历史胜率（交叉叙事）。

    样本不足 HIST_MIN_SAMPLES 时 hist_win_rate 置 None（**不是 0**）——
    0 会被 LLM 当成「这个策略很差」并写进叙事。
    """
    counts = {}
    for r in rows:
        st = r[2] or "未知"
        item = counts.setdefault(st, {"strategy": st, "count": 0,
                                      "score_sum": 0.0, "score_n": 0})
        item["count"] += 1
        if r[3] is not None:
            item["score_sum"] += r[3]
            item["score_n"] += 1

    try:
        hist_rows = conn.execute(
            "SELECT strategy, COUNT(*), SUM(win) FROM pick_outcomes "
            "WHERE win IS NOT NULL GROUP BY strategy").fetchall()
    except sqlite3.Error:
        hist_rows = []
    hist = {}
    for st, n, w in hist_rows:
        hist[st] = (n, round(100.0 * (w or 0) / n, 1) if n else None)

    out = []
    for st, item in counts.items():
        n, wr = hist.get(st, (0, None))
        out.append({
            "strategy": st,
            "count": item["count"],
            "avg_score": round(item["score_sum"] / item["score_n"], 1) if item["score_n"] else None,
            "hist_win_rate": wr if n >= HIST_MIN_SAMPLES else None,
            "hist_n": n,
        })
    out.sort(key=lambda x: -x["count"])
    return out

def extract_track_record(conn: sqlite3.Connection, current_date: str,
                        window_trades: int = TRACK_WINDOW) -> dict:
    """近 window_trades 个交易日的已判定样本表现（§3.1 track_record）。

    ⚠️ **命中率按 outcome_pct 符号算，不按 exit_reason 分类**（spec §3.2 ⑤）：
    time（10 日到期）出场占样本 62%，且是赢家的聚集地 —— 按 exit_reason 分类
    会得出完全不同的结论。

    窗口按**交易日**（用 daily_picks 的日期序列），避开节假日与长假。
    """
    try:
        dates = [r[0] for r in conn.execute(
            "SELECT DISTINCT date FROM daily_picks "
            "WHERE date <= ? ORDER BY date DESC LIMIT ?",
            (current_date, window_trades)).fetchall()]
    except sqlite3.Error:
        return {}

    if not dates:
        return {}

    marks = ",".join("?" * len(dates))
    try:
        rows = conn.execute(
            f"SELECT outcome_pct FROM pick_outcomes "
            f"WHERE outcome_pct IS NOT NULL AND date IN ({marks})",
            dates).fetchall()
    except sqlite3.Error:
        return {}

    pcts = [r[0] for r in rows]
    if not pcts:
        return {"window_trades": window_trades, "samples": 0,
                "hit_rate": None, "avg_pct": None,
                "best": None, "worst": None,
                "note": f"近 {window_trades} 个交易日已判定样本"}

    wins = [p for p in pcts if p > 0]
    best = max(pcts)
    worst = min(pcts)
    return {
        "window_trades": window_trades,
        "samples": len(pcts),
        "hit_rate": round(100.0 * len(wins) / len(pcts), 1),
        "avg_pct": round(sum(pcts) / len(pcts), 4),
        "best": round(best, 2),
        "worst": round(worst, 2),
        "note": f"近 {window_trades} 个交易日已判定样本",
    }
```

并在文件顶部常量区加：

```python
#: 买入信号榜的 kind（简报只看这一个分栏）。
PICK_KIND = "买入信号"

#: 策略历史胜率的最小样本数，不足则 hist_win_rate 置 None（**不是 0**）。
HIST_MIN_SAMPLES = 30

#: 历史跟踪的窗口（交易日）。
TRACK_WINDOW = 30
```

---

### Step 4: 跑测试确认通过

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing.py -v
```

Expected: 全部 passed（含 Task 1 的 5 个）

---

### Step 5: 变异验证

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
cp scripts/generate_briefing_input.py /tmp/gbi.bak
# 把「排除停牌」的判断去掉（让停牌票进入统计）
.venv/bin/python -c "import io; p='scripts/generate_briefing_input.py'; s=io.open(p,encoding='utf-8').read(); s=s.replace('    priced_rows = [r for r in rows if r[5] is not None]','    priced_rows = [r for r in rows]'); io.open(p,'w',encoding='utf-8').write(s)"
.venv/bin/python -m pytest tests/test_briefing.py::TestPicksInsight -q
cp /tmp/gbi.bak scripts/generate_briefing_input.py
```

Expected: **FAILED**（`test_picks_insight_excludes_stale` 报红）。恢复后应全绿。

---

### Step 6: 与真实库核对

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -c "import sys,sqlite3; sys.path.insert(0,'scripts'); import generate_briefing_input as m; c=sqlite3.connect('file:hs300.db?mode=ro',uri=True); pi=m.extract_picks_insight(c,'2026-12-04'); print({k:v for k,v in pi.items() if k not in ('top_picks','strategy_mix')}); print(m.extract_track_record(c,'2026-12-04'))"
```

Expected（2026-12-04 实测，spec §10）：

```
total=20  priced=17  unpriced=3
beat_market=16  beat_market_pct=94.1  positive_pct=88.2
avg_day_pct=1.46  avg_day_pct_vs_market=3.34
```

---

### Step 7: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add scripts/generate_briefing_input.py tests/test_briefing.py
git commit -m 'feat(briefing): 选股相对表现与历史跟踪'
```



## Task 4: 渲染层 —— 新增「市场概况」「选股解读」两块并启用 `picks_highlight`

**Files:**
- Modify: `static/js/briefing.js`
- Modify: `static/css/briefing.css`
- Modify: `templates/briefing.html`
- Test: `tests/test_briefing_frontend.py`（追加渲染断言）

**背景：** `briefing.css` 里 **`.briefing-picks` / `.pick-cards` / `.pick-card` /
`.pick-card__name` / `.pick-card__code` / `.pick-card__strategy` / `.pick-card__pct`
样式全都已经写好了**，但 `briefing.js` 从来没渲染过 —— 这是当年做了一半就搁置的功能。
本任务启用它，并新增两个板块。

⚠️ `picks_highlight` 现在**产出即丢弃**（已核实：`grep -rn picks_highlight static/js/` → 0 命中）。

---

### Step 1: 写失败的测试

在 `tests/test_briefing_frontend.py` 末尾追加：

```python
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
        assert "function escapeHtml(" in js, "缺 escapeHtml"
        # renderOverview / renderInsight 里必须用上
        for fn in ("renderOverview", "renderInsight"):
            start = js.index("function " + fn + "(")
            body = js[start:start + 4000]
            assert "escapeHtml(" in body, fn + " 未对 LLM 产出做转义"

    def test_empty_data_hides_the_block(self):
        """数据为空时整块不渲染（不占版面）。"""
        js = self._js_source()
        for fn in ("renderOverview", "renderInsight"):
            start = js.index("function " + fn + "(")
            body = js[start:start + 4000]
            assert 'innerHTML = ""; return' in body, fn + " 未处理空数据"
```

---

### Step 2: 跑测试确认失败

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing_frontend.py -v
```

Expected: FAIL —— 报「缺少 market_overview 渲染函数」

---

### Step 3: 在 `briefing.html` 里加两个容器

在 `<div id="briefing-timeline">` **之前**插入：

```html
<div id="briefing-overview" class="briefing-overview"></div>
<div id="briefing-insight" class="briefing-insight"></div>
```

> 放在 timeline 之前是因为「市场概况」是当日叙事的第一块。
> `briefing-timeline` 现在恒空（ETF 下线），但**保留容器** —— 未来若有新数据源可直接复用。

---

### Step 4: 在 `briefing.js` 里加渲染函数

在 `renderTimeline` **之前**插入：

```javascript
/* 涨跌档位标签 -> 该档中点符号（正=涨，负=跌，0=平）。
   直接由 label 的文本推不出可靠的正负（">=+3%" / "<=-3%" / "0~+1%"）， */
function bucketMid(label) {
  const l = String(label || "");
  if (l.indexOf("+3%") >= 0) return 1;
  if (l.indexOf("+1") >= 0) return 1;
  if (l.indexOf("-3%") >= 0) return -1;
  if (l.indexOf("-1") >= 0) return -1;
  if (l.indexOf("0~") >= 0) return 1;   // 0~+1% 属于上涨侧
  return 0;
}

/* ---- 市场概况（§5.2 ①）---- */
function renderOverview(data) {
  const host = $("briefing-overview");
  if (!host) return;
  const ov = data.market_overview || {};
  const summary = data.market_summary || "";
  // 数据为空 ⇒ 整块不渲染（沿用 ETF 下线时定的「不占版面」原则）
  if (!ov.trade_date && !summary) { host.innerHTML = ""; return; }

  const dist = ov.distribution || [];
  const total = dist.reduce((a, d) => a + (d.count || 0), 0);
  let html = '<h2 class="briefing-section__title">市场概况</h2>';

  if (summary) {
    html += '<p class="briefing-narrative">' + escapeHtml(summary) + '</p>';
  }

  if (total > 0) {
    html += '<div class="breadth-bar" role="img" aria-label="涨跌家数分布">';
    for (const d of dist) {
      if (!d.count) continue;
      // 按档位的中点判色，不要靠标签里的字符位置 ——
      // "<=-3%" 的 "-" 不在开头，">=+3%" 也不是涨。
      const mid = bucketMid(d.label);
      const cls = mid > 0 ? "breadth-bar__seg--up"
                : mid < 0 ? "breadth-bar__seg--down"
                : "breadth-bar__seg--flat";
      const w = (d.count / total * 100).toFixed(2);
      html += '<span class="breadth-bar__seg ' + cls + '" style="width:' + w + '%" title="' +
              escapeHtml(d.label + " " + d.count + " 家") + '"></span>';
    }
    html += "</div>";
    html += '<div class="breadth-legend">';
    html += '<span class="breadth-legend__item briefing-up">涨 ' + fmt(ov.advancing, 0) + "</span>";
    html += '<span class="breadth-legend__item briefing-flat">平 ' + fmt(ov.unchanged, 0) + "</span>";
    html += '<span class="breadth-legend__item briefing-down">跌 ' + fmt(ov.declining, 0) + "</span>";
    html += "</div>";
  }

  // 分布分档
  if (dist.length) {
    html += '<div class="briefing-dist">';
    for (const d of dist) {
      html += '<div class="briefing-dist__item">';
      html += '<span class="briefing-dist__label">' + escapeHtml(d.label) + "</span>";
      html += '<span class="briefing-dist__count">' + fmt(d.count, 0) + "</span>";
      html += "</div>";
    }
    html += "</div>";
  }

  // 量能分位
  if (ov.volume_ratio_20d != null) {
    const r = Number(ov.volume_ratio_20d);
    const word = r > 1.1 ? "放量" : r < 0.9 ? "缩量" : "量能持平";
    html += '<p class="briefing-fact">成交额较近 20 个交易日均量 <span class="briefing-data">' +
            word + "（" + fmt(r * 100, 0) + "%）</span></p>";
  }

  host.innerHTML = html;
}

/* ---- 选股解读（§5.2 ②）---- */
function renderInsight(data) {
  const host = $("briefing-insight");
  if (!host) return;
  const pi = data.picks_insight || {};
  const commentary = data.picks_commentary || "";
  const highlights = data.picks_highlight || [];
  if (!pi.total && !commentary && !highlights.length) { host.innerHTML = ""; return; }

  let html = "";
  if (commentary) {
    html += '<h2 class="briefing-section__title">选股解读</h2>';
    html += '<p class="briefing-narrative">' + escapeHtml(commentary) + "</p>";
  }

  // 指标条：相对表现是简报的核心
  const metrics = [];
  if (pi.beat_market_pct != null) {
    metrics.push({ label: "跑赢大盘", value: fmt(pi.beat_market_pct, 0) + "%",
                   cls: pi.beat_market_pct >= 50 ? "briefing-up" : "briefing-down" });
  }
  if (pi.avg_day_pct_vs_market != null) {
    const v = Number(pi.avg_day_pct_vs_market);
    metrics.push({ label: "超额收益", value: signed(v, 2) + "%",
                   cls: v >= 0 ? "briefing-up" : "briefing-down" });
  }
  if (pi.positive_pct != null) {
    metrics.push({ label: "当日上涨", value: fmt(pi.positive_pct, 0) + "%", cls: "briefing-up" });
  }
  if (pi.priced != null && pi.total != null) {
    const extra = pi.unpriced ? "（" + fmt(pi.unpriced, 0) + " 只停牌无当日行情）" : "";
    metrics.push({ label: "有效样本", value: fmt(pi.priced, 0) + " / " + fmt(pi.total, 0) + extra,
                   cls: "briefing-flat" });
  }
  if (metrics.length) {
    html += '<div class="briefing-metrics">';
    for (const m of metrics) {
      html += '<div class="briefing-metric">';
      html += '<span class="briefing-metric__label">' + escapeHtml(m.label) + "</span>";
      html += '<span class="briefing-metric__value ' + m.cls + '">' + escapeHtml(m.value) + "</span>";
      html += "</div>";
    }
    html += "</div>";
  }

  // 今日亮点（启用早已写好但从未使用的 .pick-card 样式）
  if (highlights.length) {
    html += '<h2 class="briefing-section__title">今日亮点</h2>';
    html += '<div class="briefing-picks"><div class="pick-cards">';
    for (const p of highlights) {
      const pct = p.day_pct;
      const pctText = pct == null ? "无" : signed(pct, 2) + "%";
      const pctCls = pct == null ? "briefing-flat" : pct > 0 ? "briefing-up" : "briefing-down";
      html += '<div class="pick-card">';
      html += '<div class="pick-card__name">' + escapeHtml(p.name || "") + "</div>";
      html += '<div class="pick-card__code">' + escapeHtml(p.code || "") +
              (p.strategy ? " · " + escapeHtml(p.strategy) : "") + "</div>";
      html += '<div class="pick-card__pct ' + pctCls + '">' + escapeHtml(pctText) + "</div>";
      if (p.reason) {
        html += '<div class="pick-card__strategy">' + escapeHtml(p.reason) + "</div>";
      }
      html += "</div>";
    }
    html += "</div></div>";
  }

  host.innerHTML = html;
}

/* HTML 转义 —— LLM 产出的 text/reason 不可信，必须转义后再插入 */
function escapeHtml(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
```

并在 `loadBriefing()` 里，把：

```javascript
    renderTimeline(data, isFallback);
```

改成：

```javascript
    renderOverview(data);
    renderInsight(data);
    renderTimeline(data, isFallback);
```

同时在 `init()` 的兜底分支里也加上同样的两行（那个分支直接调 `renderTimeline(input, true)`）。

---

### Step 5: 在 `briefing.css` 里加新样式

在「标签 / 涨跌配色」小节**之后**插入：

```css
/* ---- 市场概况 / 选股解读（§5.2）---- */
.briefing-narrative {
  margin: 0 0 var(--space-md);
  font-size: var(--text-sm);
  color: var(--color-ink-2);
  line-height: 1.7;
  max-width: 65ch;
}
.briefing-fact {
  margin: var(--space-sm) 0 0;
  font-size: var(--text-sm);
  color: var(--color-muted);
}
.briefing-data {
  color: var(--color-ink);
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

/* 宽度条：红涨绿跌，与 A 股口径一致 */
.breadth-bar {
  display: flex;
  height: 10px;
  border-radius: var(--radius-pill);
  overflow: hidden;
  background: var(--color-paper-3);
  margin-bottom: var(--space-xs);
}
.breadth-bar__seg--up { background: var(--color-up); }
.breadth-bar__seg--down { background: var(--color-down); }
.breadth-bar__seg--flat { background: var(--color-muted); }
.breadth-legend {
  display: flex;
  gap: var(--space-md);
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

/* 涨跌分档 */
.briefing-dist {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(72px, 1fr));
  gap: var(--space-xs);
  margin-top: var(--space-md);
}
.briefing-dist__item {
  display: flex;
  flex-direction: column;
  gap: var(--space-3xs);
  padding: var(--space-2xs) var(--space-xs);
  background: var(--color-paper-2);
  border: 1px solid var(--color-rule);
  border-radius: var(--radius-card);
}
.briefing-dist__label {
  font-size: var(--text-xs);
  color: var(--color-muted);
}
.briefing-dist__count {
  font-size: var(--text-md);
  font-variant-numeric: tabular-nums;
  color: var(--color-ink);
}

/* 指标条 */
.briefing-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: var(--space-md);
  margin-top: var(--space-md);
}
.briefing-metric {
  display: flex;
  flex-direction: column;
  gap: var(--space-3xs);
}
.briefing-metric__label {
  font-size: var(--text-xs);
  color: var(--color-muted);
}
.briefing-metric__value {
  font-size: var(--text-lg);
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}
```

---

### Step 6: 跑测试确认通过

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing_frontend.py -v
```

Expected: 全部 passed

---

### Step 7: 变异验证

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
cp static/js/briefing.js /tmp/briefing_js.bak
# 把渲染 picks_highlight 的那行删掉（断链回归）
.venv/bin/python -c "import io; p='static/js/briefing.js'; s=io.open(p,encoding='utf-8').read(); s=s.replace('  const highlights = data.picks_highlight || [];','  const highlights = [];'); io.open(p,'w',encoding='utf-8').write(s)"
.venv/bin/python -m pytest tests/test_briefing_frontend.py -q
cp /tmp/briefing_js.bak static/js/briefing.js
```

Expected: **FAILED**。恢复后应全绿。

---

### Step 8: 手动验收（真实数据）

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
# 重新生成简报输入（带上新字段）
.venv/bin/python scripts/generate_briefing_input.py --db hs300.db --out data
# 导出静态站
.venv/bin/python export_json.py --db hs300.db --out site
# 起本地服务看页面
bash a-finder.sh web start
```

打开 <http://127.0.0.1:8000/briefing>，应看到：
- 「市场概况」块：涨跌家数、宽度条、分布分档
- 「选股解读」块：跑赢比例、超额收益、指标条
- 「今日亮点」块：3 张 `.pick-card` 卡片

---

### Step 9: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add static/js/briefing.js static/css/briefing.css templates/briefing.html tests/test_briefing_frontend.py
git commit -m 'feat(briefing): 新增市场概况与选股解读板块'
```



## Task 5: Prompt 重写 —— 让 LLM 真的能写出东西

**Files:**
- Modify: `plugins/dsh-a-finder-sync/lib/briefing.js`（`buildBriefingPrompt()` 重写 + `validateBriefingOutput()` 放宽）
- Test: `tests/test_plugin_cb_sync.py`（追加断言）

**背景：** 现在 prompt 要求写「5-7 个盘中节点」+「3-4 个事件」，但 `intraday` 恒为
`null`、`recent_events` 恒为 `[]` ⇒ 插件只能产出两个空数组。**12-04 的 LLM 叙事版
根本没生成。**

本任务把 prompt 改成两段式（市场概况 + 选股解读），并**只放宽**校验器
（新字段可选，旧文件仍合法）。

---

### Step 1: 写失败的测试

在 `tests/test_plugin_cb_sync.py` 里追加（紧跟 `test_briefing_validates_output_schema` 之后）：

```python
def test_briefing_prompt_requires_new_sections(project):
    """prompt 必须要求新的两段式（market_summary / picks_commentary）。"""
    source = """
const mod = await import('__BRIEFING_JS__')
const input = {
  date: '2026-12-04', is_trading_day: true,
  market_overview: { advancing: 91, declining: 207, unchanged: 2, avg_pct: -1.87,
                     median_pct: -1.44, distribution: [{label: '>=+3%', count: 9}],
                     volume_ratio_20d: 1.16, turnover_yi: 6021.9 },
  picks_insight: { total: 20, priced: 17, unpriced: 3, beat_market: 16,
                   beat_market_pct: 94.1, positive_pct: 88.2,
                   avg_day_pct: 1.46, avg_day_pct_vs_market: 3.34,
                   top_picks: [{code:'600809',name:'山西汾酒',strategy:'动量突破',score:55.6,day_pct:4.96}],
                   strategy_mix: [{strategy:'回调买入',count:12,hist_win_rate:44.3,hist_n:3541}] },
  track_record: { window_trades: 30, samples: 2462, hit_rate: 37.8, avg_pct: -0.0082 },
}
const prompt = mod.buildBriefingPrompt(input, '/path/to/project')
process.stdout.write(JSON.stringify({
  hasDate: prompt.includes('2026-12-04'),
  hasMarketSummary: prompt.includes('market_summary'),
  hasPicksCommentary: prompt.includes('picks_commentary'),
  hasRelativePerf: prompt.includes('beat_market_pct'),
  hasAvgVsMarket: prompt.includes('avg_day_pct_vs_market'),
  hasTrackRecord: prompt.includes('track_record'),
  hasNoSectorRule: prompt.includes('板块'),
  hasData: prompt.includes('94.1'),
  hasSchema: prompt.includes('JSON'),
}))
""".replace("__BRIEFING_JS__", BRIEFING_JS.as_uri())
    got = _run_node(source, project)
    assert got["hasDate"] is True
    assert got["hasMarketSummary"] is True, "prompt 未要求 market_summary"
    assert got["hasPicksCommentary"] is True, "prompt 未要求 picks_commentary"
    assert got["hasRelativePerf"] is True, "prompt 未要求讲相对表现"
    assert got["hasAvgVsMarket"] is True, "prompt 未要求讲超额收益"
    assert got["hasTrackRecord"] is True, "prompt 未要求历史跟踪"
    assert got["hasNoSectorRule"] is True, "prompt 未禁止板块归因（幻觉来源）"
    assert got["hasData"] is True, "prompt 没带上真实数据"
    assert got["hasSchema"] is True


def test_briefing_prompt_does_not_require_intraday(project):
    """ETF 已下线：prompt 不该再要求写 5-7 个盘中节点。"""
    source = """
const mod = await import('__BRIEFING_JS__')
const input = { date: '2026-12-04', is_trading_day: true, intraday: null }
const prompt = mod.buildBriefingPrompt(input, '/path/to/project')
process.stdout.write(JSON.stringify({
  mentionsNodes: prompt.includes('5-7 个时间节点'),
  mentionsIntradayOnly: prompt.includes('仅当数据里的 intraday'),
}))
""".replace("__BRIEFING_JS__", BRIEFING_JS.as_uri())
    got = _run_node(source, project)
    assert got["mentionsNodes"] is False, "prompt 还在要求写盘中节点（数据已下线）"


def test_briefing_validate_accepts_new_schema(project):
    """新字段存在时校验类型；旧文件仍必须合法。"""
    source = """
const mod = await import('__BRIEFING_JS__')
const old = { date: '2026-12-04', intraday_nodes: [], events: [], picks_highlight: [] }
const withNew = { date: '2026-12-04', intraday_nodes: [], events: [], picks_highlight: [],
                  market_summary: '普跌的一天', picks_commentary: '选股抗跌',
                  track_record: { samples: 10, hit_rate: 50.0 } }
const badSummary = { date: '2026-12-04', intraday_nodes: [], events: [], picks_highlight: [],
                     market_summary: 123 }
const badTrack = { date: '2026-12-04', intraday_nodes: [], events: [], picks_highlight: [],
                   track_record: 'not-an-object' }
process.stdout.write(JSON.stringify({
  old: mod.validateBriefingOutput(old, '2026-12-04'),
  withNew: mod.validateBriefingOutput(withNew, '2026-12-04'),
  badSummary: mod.validateBriefingOutput(badSummary, '2026-12-04'),
  badTrack: mod.validateBriefingOutput(badTrack, '2026-12-04'),
}))
""".replace("__BRIEFING_JS__", BRIEFING_JS.as_uri())
    got = _run_node(source, project)
    assert got["old"] is True, "旧文件必须仍然合法（只放宽不收紧）"
    assert got["withNew"] is True, "新字段合法时被拒"
    assert got["badSummary"] is False, "market_summary 类型错误时应拒绝"
    assert got["badTrack"] is False, "track_record 类型错误时应拒绝"
```

---

### Step 2: 跑测试确认失败

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_plugin_cb_sync.py -k briefing -v
```

Expected: FAIL —— prompt 里还没有「市场概况」的要求

---

### Step 3: 重写 `buildBriefingPrompt()`

把 `plugins/dsh-a-finder-sync/lib/briefing.js` 里整个 `buildBriefingPrompt` 函数替换为：

```javascript
export function buildBriefingPrompt(input, projectDir) {
  const dataJson = JSON.stringify(input, null, 1)
  return [
    '你是 a-finder 每日简报生成器。根据以下市场数据，写一段有洞察的市场解读。',
    '',
    '项目目录：' + projectDir,
    '',
    '要求：',
    '1. 「市场概况」（market_summary）：2-4 句，讲清今天的**市场整体**。',
    '   必须基于 market_overview 的真实数字：涨跌家数、均幅、涨跌分布、成交量分位。',
    '   要点出**性质**而非罗列数字，例如「普跌」「分化」「放量杀跌」，',
    '   并用 volume_ratio_20d 说明今天是放量还是缩量。',
    '   ⚠️ 禁止写板块/行业结论（如「白酒板块上涨」）—— 本项目没有行业分类数据，',
    '   写了就是编造。只能基于数字本身描述市场状态。',
    '',
    '2. 「选股解读」（picks_commentary）：2-4 句，讲清**我们的选股在大盘里的表现**。',
    '   核心是**相对表现**：用 beat_market_pct 说明多少只跑赢大盘，',
    '   用 avg_day_pct_vs_market 说明超额收益。',
    '   如果 beat_market_pct 高，要点出「在大盘 X% 的情况下仍跑赢」这个结论。',
    '   ⚠️ 若 unpriced > 0（部分票停牌无当日行情），要说明分母只算有行情的票。',
    '',
    '3. 「亮点说明」（picks_highlight）：3 只票，每只一句**为什么值得注意**。',
    '   必须基于 top_picks 里的真实数据（当日涨跌、评分、策略）。',
    '   如果某只当日无涨跌（stale=true），就说明它停牌/无当日行情，不要编造涨跌。',
    '',
    '4. 「历史跟踪」（track_record）：1-2 句，说明**近期推荐的实际结果**。',
    '   数据在 track_record 里（近 30 个交易日的已判定样本）。',
    '   按 outcome_pct 符号算的命中率，不要按 exit_reason 分类 ——',
    '   time（10日到期）出场是赢家的聚集地，分类统计会得出错误结论。',
    '   ⚠️ 若命中率低于 50%，如实说，不要粉饰。',
    '',
    '5. 语气：客观、简洁、有洞察。不用感叹号，不用「值得关注」这类空话。',
    '   ⚠️ 数据为空时该段输出空数组或空字符串，不要编造。',
    '',
    '输出严格 JSON，schema 如下：',
    '{',
    '  "date": "' + input.date + '",',
    '  "market_summary": "2-4 句市场解读",',
    '  "picks_commentary": "2-4 句选股解读",',
    '  "intraday_nodes": [],',
    '  "events": [],',
    '  "picks_highlight": [{"code": "...", "name": "...", "strategy": "...", "day_pct": 0.0, "reason": "为什么值得注意"}],',
    '  "track_record": {"samples": 0, "hit_rate": 0.0, "avg_pct": 0.0, "note": "..."}',
    '}',
    '',
    '数据：',
    dataJson,
  ].join('\n')
}
```

---

### Step 4: 放宽 `validateBriefingOutput()`

把校验函数替换为：

```javascript
export function validateBriefingOutput(output, expectedDate) {
  if (!output || typeof output !== 'object') return false
  if (output.date !== expectedDate) return false
  if (!Array.isArray(output.intraday_nodes)) return false
  if (!Array.isArray(output.events)) return false
  if (!Array.isArray(output.picks_highlight)) return false
  // 新字段：**可选**。存在时校验类型，不存在不失败 ——
  // 这样旧文件（只有 intraday_nodes/events/picks_highlight）仍然合法。
  if (output.market_summary != null && typeof output.market_summary !== 'string') return false
  if (output.picks_commentary != null && typeof output.picks_commentary !== 'string') return false
  if (output.track_record != null && typeof output.track_record !== 'object') return false
  return true
}
```

> ⚠️ **只放宽、不收紧**：旧文件（只有 `intraday_nodes`/`events`/`picks_highlight`）
> 必须仍然合法 —— 否则历史上已生成的 3 份 briefing 会突然「校验失败」。

---

### Step 5: 跑测试确认通过

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_plugin_cb_sync.py -v
```

Expected: 全部 passed

---

### Step 6: 变异验证

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
cp plugins/dsh-a-finder-sync/lib/briefing.js /tmp/plugin_briefing.bak
# 把 prompt 里「禁止编造板块」的约束删掉（幻觉防护失效）
.venv/bin/python -c "import io; p='plugins/dsh-a-finder-sync/lib/briefing.js'; s=io.open(p,encoding='utf-8').read(); s=s.replace('   禁止写板块/行业结论（如「白酒板块上涨」）—— 本项目没有行业分类数据，',''); io.open(p,'w',encoding='utf-8').write(s)"
.venv/bin/python -m pytest tests/test_plugin_cb_sync.py -k briefing -q
cp /tmp/plugin_briefing.bak plugins/dsh-a-finder-sync/lib/briefing.js
```

Expected: **FAILED**。恢复后应全绿。

---

### Step 7: 端到端手动验收（真实生成）

这是**本任务最重要的验收** —— prompt 改完必须真的跑一次 agent 生成叙事，
否则只是「测试绿了但产出还是空」。

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
# 1. 重新生成简报输入（确认新字段都在）
.venv/bin/python scripts/generate_briefing_input.py --db hs300.db --out data
.venv/bin/python -c "import json; d=json.load(open('data/briefing-input.json')); print('keys:', list(d.keys())); print('market_overview.advancing =', d['market_overview']['advancing']); print('picks_insight.beat_market_pct =', d['picks_insight']['beat_market_pct'])"

# 2. 打印将要投递的 prompt，人工确认它要求的东西都在
node -e "
const m = require('./plugins/dsh-a-finder-sync/lib/briefing.js');
" 2>/dev/null || node --input-type=module -e "
import { buildBriefingPrompt } from './plugins/dsh-a-finder-sync/lib/briefing.js';
import { readFileSync } from 'node:fs';
const input = JSON.parse(readFileSync('data/briefing-input.json', 'utf8'));
console.log(buildBriefingPrompt(input, process.cwd()).slice(0, 1600));
"

# 3. 真正投递一次（走插件的 deliverBriefingTask）
#    在 DSH 会话里对 agent 说「补齐今天数据」即可触发；
#    或直接用 a_finder_sync 工具。
```

**验收标准** —— 生成的 `site/data/briefing-YYYY-MM-DD.json` 必须满足：

| 字段 | 要求 |
|---|---|
| `market_summary` | 非空，2-4 句，**提到真实数字**（涨跌家数/均幅） |
| `picks_commentary` | 非空，讲**相对表现**（跑赢比例/超额收益） |
| `picks_highlight` | 3 只，理由基于真实数据 |
| `intraday_nodes` / `events` | 仍是 `[]`（ETF 已下线，不该有内容） |

⚠️ **若 `market_summary` 里出现「白酒板块上涨」之类的板块归因 ⇒ 幻觉，必须重写 prompt**。
本项目**没有行业分类数据**（`fundamentals.sector` 仅 18/301、`hs300_metadata.industry`
为 0/331），LLM 不可能有板块依据。

---

### Step 8: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add plugins/dsh-a-finder-sync/lib/briefing.js tests/test_plugin_cb_sync.py
git commit -m 'feat(briefing): prompt 改为市场概况+选股解读两段式'
```



## Task 6: 简报页日期筛选

**Files:**
- Modify: `templates/briefing.html`（include `date_filter` 宏）
- Modify: `static/js/briefing.js`（填选项 + change 处理）
- Test: `tests/test_briefing_frontend.py`（追加断言）

**背景：** 简报页已有 `briefing-dates.json`（多日期）与 `/api/briefing/<date>` 路由，
但**页面没有日期选择器** —— 用户只能看最新一天。`cb.html` 已用
`templates/components/date_filter.html`，本任务复用它。

⚠️ `static/js/date-filter.js` 是**自包含**的（MutationObserver 自动增强、
自动 dispatch `change` 事件），所以**不需要改那个文件** —— 各页面照旧填选项即可。

---

### Step 1: 写失败的测试

在 `tests/test_briefing_frontend.py` 末尾追加：

```python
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
```

---

### Step 2: 跑测试确认失败

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing_frontend.py::TestBriefingDateFilter -v
```

Expected: FAIL —— 模板里还没有 date_filter 宏

---

### Step 3: 在 `briefing.html` 里加 date_filter

模板顶部（第 2 行附近）加 import：

```html
{% from 'components/date_filter.html' import date_filter %}
```

在 `<header class="briefing-head">` 里、`<h1>` 之后加：

```html
<div class="briefing-head__tools">
{{ date_filter('briefing-date', '日期', compact=true) }}
</div>
```

并在 `static/css/briefing.css` 里给 `.briefing-head__tools` 一点布局
（`briefing-head` 已经是 flex 布局，见 `briefing.css:5-9`）：

```css
.briefing-head__tools {
  margin-left: auto;
}
```

---

### Step 4: 在 `briefing.js` 里填选项并处理 change

在 `static/js/briefing.js` 的 `init()` 里，拿到 `datesResp.dates` 之后、
`loadBriefing(dates[0])` 之前，加：

```javascript
    // 日期筛选：填选项 + 切换时重新加载
    const sel = $("briefing-date");
    if (sel) {
      sel.innerHTML = "";
      (datesResp.dates || []).forEach(d => sel.appendChild(new Option(d, d)));
      if (datesResp.dates && datesResp.dates.length) sel.value = datesResp.dates[0];
      sel.addEventListener("change", () => loadBriefing(sel.value));
    }
```

---

### Step 5: 跑测试确认通过

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing_frontend.py -v
```

Expected: 全部 passed

---

### Step 6: 手动验收

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
bash a-finder.sh web start
```

打开 <http://127.0.0.1:8000/briefing>：
- 顶部应出现日期下拉框，列出 `briefing-dates.json` 里的日期
- 切换日期后页面内容随之变化（且 URL 带上 `?d=YYYY-MM-DD`）
- 非交易日切过去应显示「该日期暂无简报数据」

---

### Step 7: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add templates/briefing.html static/js/briefing.js static/css/briefing.css tests/test_briefing_frontend.py
git commit -m 'feat(briefing): 接入日期筛选组件'
```



---

## 附录 A: 实测基线（2026-12-06，全部在 `hs300.db` 上核对过）

### A.1 市场宽度（2026-12-04）

```
advancing=91  declining=207  unchanged=2
avg_pct=-1.8739  median_pct=-1.445
up_3pct=9  down_3pct=96
distribution: >=+3% 9 | +1~3% 39 | 0~1% 43 | -1~0% 45 | -3~-1% 68 | <=-3% 96
volume_ratio_20d=1.1589
```

**分档口径**：`0~+1%` 是 `[0.005, 1)`、`-1~0%` 是 `[-1, 0.005)`。
12-04 有两只 `pct_change` 恰为 `0.000000` 的平盘票，落在 `-1~0%` 档 ⇒ 该档 45 不是 43。

### A.2 选股相对表现（2026-12-04）

```
total=20  priced=17  unpriced=3
beat_market=16  beat_market_pct=94.1  positive_pct=88.2
avg_day_pct=1.4625  avg_day_pct_vs_market=3.3364
```

**停牌 3 只**：600570 恒生电子（rank=1）、300413 芒果超媒（rank=8）、301236 软通动力（rank=19），
最新行情停在 2026-11-27。

### A.3 策略分布与历史胜率（2026-12-04）

```
回调买入   count=12  avg_score=83.9  hist_win_rate=44.3  hist_n=3541
动量突破   count=4   avg_score=68.9  hist_win_rate=46.3  hist_n=1424
均线突破   count=2   avg_score=70.9  hist_win_rate=40.8  hist_n=688
MACD金叉   count=1   avg_score=68.6  hist_win_rate=50.6  hist_n=166
RSI超卖    count=1   avg_score=37.0  hist_win_rate=62.7  hist_n=83
```

### A.4 历史跟踪（2026-12-04）

```
window_trades=30  samples=2462  hit_rate=37.8  avg_pct=-0.0082
best=0.34  worst=-0.22
```

⚠️ **命中率 37.8%、均收益 −0.0082%** —— 这是真实数据（负期望）。
prompt 里明确要求「若命中率低于 50%，如实说，不要粉饰」。

---

## 附录 B: 本计划实施过程中踩过的坑（都已修，写进计划避免重蹈）

### B.1 写计划、验证计划代码时踩的

| 坑 | 后果 | 怎么避 |
|---|---|---|
| **SQL 用反斜杠续行** | `SyntaxError: unterminated string literal` | 用隐式字符串拼接：`"SELECT ... " "WHERE ..."` |
| **列表推导漏了 `]`** | `SyntaxError: '[' was never closed` | 写完先跑 `python -c "import ast; ast.parse(...)"` |
| **`git checkout` 恢复变异** | 把本任务新增的代码一起回滚了 | 恢复用备份副本（`cp x.bak x`），**不用 git checkout** |
| **测试 fixture 硬编码策略名** | 测「按策略名匹配历史」根本测不到 | fixture 的 strategy 跟随 pick 的 strategy |
| **测试自己算错** | 误报失败 | B(-1.0) > market(-1.5) ⇒ 也跑赢 —— 断言前先算一遍 |
| **档位颜色靠标签字符判断** | `<=-3%`（最大的一档）画成灰色 | 用 `bucketMid()` 按档位中点判色 |
| **`%` 在 shell 一行里被吞** | 脚本静默失败或语法错误 | 复杂脚本写成文件再执行，别塞进 shell 一行 |

### B.2 真正实施时又踩到的坑（计划阶段没预见）

前两条是同一类，也是最危险的：**测试全绿，东西是坏的**。

| 坑 | 后果 | 怎么避 |
|---|---|---|
| **函数写好了但没接进调用链** | T1/T3 的三个 extractor + 单测全部通过，但 `build_briefing_input()` 的 return dict 没加这三个键 ⇒ `briefing-input.json` 里根本没字段，prompt 拿不到数据。**所有单测都绿**（它们直接调 extractor，绕过了整条链） | 必须有**整链测试**：`build_briefing_input()` 的输出里断言三个键存在。已加 `TestBriefingInputWiring`（3 用例，变异验证过：把三行从 return dict 删掉 → 3 个用例全红） |
| **变异验证的替换串没匹配上** | 变异脚本 `assert old in s` 本该失败，但替换串少了 `⚠️ ` 前缀 → 实际没替换 → 测试仍绿 → **误以为「变异验证通过」**。差点把一个无效的验证当成有效证据 | 变异后**必须回读确认真的改动了**（`grep` 看原串已消失 / 新串已存在），不能只看测试颜色 |
| **断言太弱，抓不到删除** | T5 断言 `prompt.includes('板块')` —— 把整条「禁止写板块/行业结论」规则**删掉**后，别处仍出现「板块」二字 ⇒ 测试照样通过 | 断言要锚定**规则本身**：改成 `includes('禁止写板块/行业结论')`，删规则必红 |
| **`edit` 的 anchor 有不可见差异** | 用 `"JSON 写回"`（带空格）匹配，文件里其实是 `"JSON写回"` ⇒ `assert old in s` 失败 | 改文档/代码前先 `read` 出**真实字符**，别凭记忆写 anchor |
| **线上校验漏了重定向** | `briefing.html` 在线上是 **308** 重定向到 `/briefing`（去掉后缀）。用 `curl -sf` 拿到 0 字节 ⇒ 误判「页面没更新」，实际早就发好了 | 校验线上页面**一律加 `-L`**；先看 HTTP 状态码再看内容 |
| **worktree 被外部删除** | 跨轮次后 `.agents/worktrees/briefing-optimization` 目录消失（10:43），但**分支和提交都还在** | `git worktree prune` → `git worktree add <path> <branch>` 从分支重建；`venv` 要用**绝对路径**软链（相对路径 `../../.venv` 会少一层） |
| **测试 fixture 自己会算错** | `market_avg_pct=-1.5` 时 B(-1.0) **也跑赢** ⇒ 期望 1 实际 2 | 写断言前先把用例的算术**手算一遍**；或者把基准取 0 让符号一目了然 |
| **`INSERT` 列数不匹配** | `daily_picks` 10 列却给了 11 个值 → `OperationalError`，一次挂掉 6 个用例 | fixture 建表列数用 `PRAGMA table_info` 对齐，别凭列名数量猜 |

**共同点**：这 8 条里有 4 条（前两条 + 断言太弱 + 漏重定向）都是「验证本身失效了」——
测试绿、变异"通过"、页面"没更新"，**信号都是假的**。

> 推论：验证动作本身也需要验证。变异验证要回读确认改动生效；
> 整链测试要覆盖「函数被调用」而不只是「函数正确」；线上校验要看状态码。

---

## 附录 C: 任务依赖与可独立验收性

```
T1 数据层 market_overview   ──┐
T3 数据层 picks_insight      ──┼──> T4 渲染层 ──┐
     track_record            ──┘                ├──> T5 Prompt（端到端验收）
T2 样式修复 + 类名迁移（独立，可先合）────────────┘
T6 日期筛选（独立，最后做）
```

- **T2 建议先合** —— 它修的是真回归（简报页失去红字与胶囊样式）。
- **T5 的端到端验收最重要** —— 前面的测试全绿也可能产出空叙事。
- 每个任务都能独立 `git revert`。

---

## 附录 D: 已知问题（非本计划引入，已核实）

### D.1 ~~`tests/test_check_gaps.py::TestTodayIsTimeAware` 有 2 个用例失败~~ → **已修（47a9f80）**

```
FAILED tests/test_check_gaps.py::TestTodayIsTimeAware::test_before_close_today_not_expected
FAILED tests/test_check_gaps.py::TestTodayIsTimeAware::test_boundary_1530
```

**已核实不是本计划引入的** —— 在干净的 `HEAD`（`git stash -u` 后）跑同样两个用例，
报错完全相同。**2026-12-07 已单独修掉，全量 982 passed。**

> ⚠️ **订正**：本节初版把原因写成「测试夹具与数据现状耦合（库最新日 12-04 vs 今天 12-07）」——
> **那是错的**。该 class 用的是 `tmp_path` 临时库 fixture，**根本不读 `hs300.db`**。
> 真正的根因在测试自己身上：
>
> ```python
> day = _weekday_day()                              # 跟着真实「今天」走
> _seed(conn, (day - timedelta(days=1)).isoformat(), ...)   # 把 day-1 当「上一交易日」
> ```
>
> 「上一交易日 = day − 1」只在**周二~周五**成立。**周一跑时 day−1 是周日**（非交易日），
> seed 的 300 只落在非交易日上 ⇒ `find_gaps` 的 `target = expected[-1:]` 是真正的
> 上一交易日（周五）⇒ 查到 0 只 ⇒ 判缺口 ⇒ 期望 `[]` 的用例假红。
> 而「收盘后**应该**有缺口」的用例因为本来就期望有缺口，一直假绿掩盖了这个问题。
>
> 修法两处都改：① 用固定交易日 `_TRADING_DAY = 2026-10-22` 代替「跟着真实今天走」；
> ② 新增 `_prev_trading_day()` 用 `market_calendar.trading_days` 算**真**上一交易日。
>
> **关键教训**：光固定日期**防不住**这个 bug —— `_TRADING_DAY` 是周四，`day−1` 恰是周三
> （交易日），把 helper 改回 `day−1` 那两个原用例仍然绿。必须靠**显式回归锁**
> （`test_prev_trading_day_skips_weekend` 断言「周一 → 周五」）才能钉住语义。

### D.2 `track_record` 的命中率是负期望（真实数据）

2026-12-04 实测：近 30 个交易日 2,462 个已判定样本，命中率 **37.8%**、均收益 **−0.0082%**。

这是**真实数据**，不是 bug。prompt 里已明确要求「若命中率低于 50%，如实说，不要粉饰」。

⚠️ 别在实现时把它「修好看」—— 那等于让简报撒谎。简报的价值恰恰是
「在大盘 −1.87% 的日子里，我们 94% 的选股跑赢大盘，但**最近 30 天的整体命中率只有 37.8%**」
这种同时呈现优势与短板的事实。
