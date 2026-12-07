# 每日简报接入凯利证据层 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让每日简报展示今日各策略的「历史证据质量 + 建议止损」，数据以 `kelly.py` 为唯一来源。

**Architecture:** 数据层把 `_strategy_mix()` 从「自己写 SQL 算胜率」改为调用 `kelly.kelly_params()`，产出 9 个字段；渲染层把这个一直「有数据但没人看见」的结构首次渲染成表；prompt 加一段限制严格的措辞要求。**`f*` 不进 payload。**

**Tech Stack:** Python 3.10+ / SQLite / Vanilla ES6 / Jinja2 / pytest

**Spec:** `docs/superpowers/specs/2026-12-07-briefing-kelly-evidence-design.md`

---

## 文件结构

| 文件 | 职责 | 本次改动 |
|---|---|---|
| `scripts/generate_briefing_input.py` | 简报数据提取 | 加 `sys.path` 兜底 + `import kelly`；重写 `_strategy_mix`；新增 `_kelly_params_safe` |
| `static/js/briefing.js` | 前端渲染 | `renderInsight()` 内新增「策略证据」表 |
| `static/css/briefing.css` | 样式 | 新增 `.briefing-muted` |
| `plugins/dsh-a-finder-sync/lib/briefing.js` | LLM prompt | 「选股解读」段追加证据要求与两条禁令 |
| `tests/test_briefing.py` | 数据层测试 | 新增 `TestStrategyEvidence` |
| `tests/test_briefing_frontend.py` | 前端测试 | 新增表格相关用例 |
| `tests/test_plugin_cb_sync.py` | prompt 测试 | 新增断言 |
| `CLAUDE.md` | 项目文档 | 记录证据层与「不放 f*」的原因 |

---

## Task 1: 数据层 —— `_strategy_mix` 接凯利

**Files:**
- Modify: `scripts/generate_briefing_input.py`
- Test: `tests/test_briefing.py`（新增 `TestStrategyEvidence`）

### ⚠️ 第一步必须先加 `sys.path` 兜底（否则 CI 崩）

`generate_briefing_input.py` 现在**只 import 标准库**，没有 `sys.path` 兜底。
一旦加 `import kelly`，以脚本方式运行（`python3 scripts/generate_briefing_input.py`）时
`sys.path[0]` 是 **`scripts/`** ⇒ 仓库根不在导入路径 ⇒ **`ModuleNotFoundError`**。

已实测复现（干净解释器，脚本放在 `scripts/` 下）：

```
$ /usr/bin/python3 scripts/_probe_kelly_import.py
  File ".../scripts/_probe_kelly_import.py", line 1, in <module>
    import kelly
ModuleNotFoundError: No module named kelly
```

**本机 pytest 测不出来**：`.venv` 是 uv 建的，会把项目根塞进 `sys.path`。
这是 CLAUDE.md「坑 D」，`tests/test_scripts_run_as_scripts.py` 就是为它写的。

---

### Step 1: 写失败的测试

在 `tests/test_briefing.py` 末尾追加：

```python
class TestStrategyEvidence:
    """策略证据层：strategy_mix 接凯利（spec §5 数据契约）。"""

    def _make_conn(self, tmp_path, outcomes):
        """只建 pick_outcomes（_strategy_mix 不需要 prices）。

        outcomes: [(code, strategy, outcome_pct, win)]
        """
        import sqlite3
        conn = sqlite3.connect(tmp_path / "e.db")
        conn.execute(
            "CREATE TABLE pick_outcomes (date TEXT, source TEXT, code TEXT, "
            "strategy TEXT, name TEXT, kind TEXT, score REAL, buy REAL, stop REAL, "
            "target REAL, exit_date TEXT, exit_price REAL, outcome_pct REAL, "
            "win INT, labeled_at TEXT, exit_reason TEXT)")
        for code, st, pct, win in outcomes:
            conn.execute(
                "INSERT INTO pick_outcomes (date,source,code,strategy,name,kind,"
                "score,buy,stop,target,exit_date,exit_price,outcome_pct,win,"
                "labeled_at,exit_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("2026-12-04", "live", code, st, "X", "买入信号", 50.0, 10.0, 9.0,
                 12.0, "2026-12-04", 10.5, pct, win, "2026-12-04", "time"))
        conn.commit()
        return conn

    @staticmethod
    def _rows(*items):
        """与 extract_picks_insight 传给 _strategy_mix 的形状一致：
        (code, name, strategy, score)。"""
        return [(c, "名", st, 80.0) for c, st in items]

    def test_fields_complete_and_no_f_star(self, tmp_path):
        """9 个字段齐全；**f_star 绝不能出现**（spec §4.1）。"""
        import json
        mod = _load_script()
        conn = self._make_conn(
            tmp_path,
            [("A", "回调买入", 0.05, 1)] * 60 + [("A", "回调买入", -0.03, 0)] * 40)
        out = mod._strategy_mix(conn, self._rows(("A", "回调买入")))
        assert len(out) == 1
        item = out[0]
        for key in ("strategy", "count", "avg_score", "hist_n", "hist_win_rate",
                    "expectancy_pct", "stable", "enough_samples", "implied_stop_pct"):
            assert key in item, "缺字段 " + key
        blob = json.dumps(item, ensure_ascii=False)
        assert "f_star" not in blob, "f* 不许进 payload（会被 LLM 复述 / 被误读成满仓）"

    def test_implied_stop_none_means_negative_expectancy(self, tmp_path):
        """负期望 ⇒ implied_stop_pct 为 None，即使样本充足。"""
        mod = _load_script()
        # 200 条：60 赢 +3%，140 输 -5% ⇒ E = -2.60%
        conn = self._make_conn(
            tmp_path,
            [("A", "回调买入", 0.03, 1)] * 60 + [("A", "回调买入", -0.05, 0)] * 140)
        item = mod._strategy_mix(conn, self._rows(("A", "回调买入")))[0]
        assert item["hist_n"] == 200
        assert item["enough_samples"] is True
        assert item["expectancy_pct"] < 0
        assert item["implied_stop_pct"] is None

    def test_two_gates_are_independent(self, tmp_path):
        """n=35：胜率能给（>=30），但期望不可信（<150）。两门槛不能合并。"""
        mod = _load_script()
        # 35 条：20 赢 +5%，15 输 -3% ⇒ E = +1.57%
        conn = self._make_conn(
            tmp_path,
            [("B", "动量突破", 0.05, 1)] * 20 + [("B", "动量突破", -0.03, 0)] * 15)
        item = mod._strategy_mix(conn, self._rows(("B", "动量突破")))[0]
        assert item["hist_n"] == 35
        assert item["hist_win_rate"] == 57.1, "n>=30 时胜率必须给"
        assert item["enough_samples"] is False, "n<150 时 enough_samples 必须 False"
        assert item["expectancy_pct"] > 0
        assert item["implied_stop_pct"] is not None, "正期望必须给建议止损"

    def test_degrades_when_kelly_raises(self, tmp_path, monkeypatch):
        """凯利炸了不许带崩简报 —— 仍返回旧字段。"""
        mod = _load_script()
        conn = self._make_conn(tmp_path, [("A", "回调买入", 0.05, 1)] * 40)

        def boom(*a, **k):
            raise RuntimeError("kelly exploded")

        monkeypatch.setattr(mod.kelly, "kelly_params", boom)
        item = mod._strategy_mix(conn, self._rows(("A", "回调买入")))[0]
        assert item["strategy"] == "回调买入"
        assert item["count"] == 1
        assert item["hist_n"] == 0
        assert item["hist_win_rate"] is None
        assert item["expectancy_pct"] is None
        assert item["stable"] is False
        assert item["enough_samples"] is False
        assert item["implied_stop_pct"] is None

    def test_no_nan_in_json(self, tmp_path):
        """所有数值必须是有限值（spec §5.4）。

        `json.dumps(allow_nan=False)` 遇到 NaN/Infinity 会抛 ValueError，
        所以这条同时锁住了「payload 能安全序列化」。
        """
        import json
        mod = _load_script()
        # 全是赢家（l=0）与全是输家（b=0）这两种退化形态最容易出 NaN
        conn = self._make_conn(tmp_path, [("A", "回调买入", 0.05, 1)] * 40)
        item = mod._strategy_mix(conn, self._rows(("A", "回调买入")))[0]
        json.dumps(item, allow_nan=False)  # 不抛异常即通过
```

### Step 2: 跑测试确认失败

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing.py::TestStrategyEvidence -v
```

Expected: 5 failed —— `AttributeError: module ... has no attribute kelly`（`mod.kelly` 还不存在）。

### Step 3: 加 `sys.path` 兜底 + import

在 `scripts/generate_briefing_input.py` 的 import 区（`from pathlib import Path` 之后）加：

```python
import sys

# ⚠️ 脚本方式运行（python3 scripts/xxx.py）时 sys.path[0] 是 scripts/，
# 仓库根不在导入路径上 ⇒ 下面 import kelly 会 ModuleNotFoundError。
# CI 正是这么调用的（CLAUDE.md「坑 D」）。本机 .venv 是 uv 建的、会把项目根
# 塞进 sys.path，所以 pytest 全绿也测不出来 —— 必须显式兜底。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import kelly  # noqa: E402  （必须在 sys.path 兜底之后）
from db_repository import fetch_pick_outcomes  # noqa: E402
```

### Step 4: 重写 `_strategy_mix` 并加 `_kelly_params_safe`

把整个 `_strategy_mix` 函数替换为下面两个函数：

```python
def _kelly_params_safe(conn: sqlite3.Connection) -> dict:
    """凯利参数（策略名 → KellyParams）；任何异常都降级为空 dict。

    简报是**降级型产物**：凯利算不出来时宁可少一块信息，也不能让整份简报生成失败。
    """
    try:
        rows = fetch_pick_outcomes(conn, judged_only=True)
        return kelly.kelly_params(rows, kelly.KellyConfig())
    except Exception:
        return {}


def _strategy_mix(conn: sqlite3.Connection, rows: list) -> list:
    """今日各策略的入选只数 + 该策略的历史证据（凯利口径）。

    ⚠️ 历史统计**以 kelly.kelly_params() 为唯一来源** —— 不要在这里另写 SQL 算胜率。
    实测两者等价（hist_n == kelly.n 17/17 一致、hist_win_rate == round(p*100, 1)），
    重复实现只会让两处数字悄悄漂移。

    两个门槛**故意分开**，不能合并：
      - HIST_MIN_SAMPLES(30)   → hist_win_rate 是否为 None
      - KELLY_MIN_SAMPLES(150) → enough_samples
    「胜率能给但期望不可信」是常见状态（实测 RSI超卖 n=83 就是这样）。

    ⚠️ **不放 f_star / f_star_adj**：当前 b/l 只有 2.5%-10.5%，凯利给的理论仓位会到
    1756%（RSI超卖），放进 payload 一定会被 LLM 复述、被读者误读成「满仓」。
    见 spec §4.1。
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

    kelly_by_strategy = _kelly_params_safe(conn)

    out = []
    for st, item in counts.items():
        kp = kelly_by_strategy.get(st)
        out.append({
            "strategy": st,
            "count": item["count"],
            "avg_score": (round(item["score_sum"] / item["score_n"], 1)
                          if item["score_n"] else None),
            "hist_n": kp.n if kp else 0,
            "hist_win_rate": (round(kp.p * 100, 1)
                              if kp and kp.n >= HIST_MIN_SAMPLES else None),
            "expectancy_pct": round(kp.expectancy * 100, 2) if kp else None,
            "stable": bool(kp.stable) if kp else False,
            "enough_samples": bool(kp.enough_samples) if kp else False,
            "implied_stop_pct": (round(kp.implied_stop * 100, 2)
                                 if kp and kp.implied_stop is not None else None),
        })
    out.sort(key=lambda x: -x["count"])
    return out
```

### Step 5: 跑测试确认通过

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing.py -v
```

Expected: 全部 passed（既有 28 个 + 新增 5 个 = 33）。

### Step 6: 验证「脚本方式运行」不再崩

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python scripts/generate_briefing_input.py --db hs300.db --out /tmp/e2e
```

Expected: 打印 `[briefing] /tmp/e2e/briefing-input.json ...`，退出码 0。

**并且**用**干净解释器**验证 import 路径（这才是 CI 真实场景）：
先把这段存成 `/tmp/probe_syspath.py`：

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import kelly
print("ok")
```

然后：

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
cp /tmp/probe_syspath.py scripts/_probe_tmp.py
/usr/bin/python3 scripts/_probe_tmp.py; echo "exit=$?"
rm -f scripts/_probe_tmp.py
```

Expected: 打印 `ok`、`exit=0`。

### Step 7: 变异验证（强制）

**备份 → 改坏 → 确认红 → 从备份恢复**（不要用 `git checkout`，它会回滚本任务新增的代码）。

把这段存成 `/tmp/mut_t1.py`：

```python
import io

p = "scripts/generate_briefing_input.py"
s = io.open(p, encoding="utf-8").read()
old = chr(34) + "hist_win_rate" + chr(34) + ": (round(kp.p * 100, 1)"
assert old in s, "变异目标没找到"
s = s.replace(old, chr(34) + "hist_win_rate" + chr(34) + ": (0.0)", 1)
io.open(p, "w", encoding="utf-8").write(s)
print("mutated")
```

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
cp scripts/generate_briefing_input.py /tmp/gbi_task1.bak
.venv/bin/python /tmp/mut_t1.py
grep -n "hist_win_rate.: (0.0)" scripts/generate_briefing_input.py || echo "变异没生效！"
.venv/bin/python -m pytest tests/test_briefing.py::TestStrategyEvidence -q
cp /tmp/gbi_task1.bak scripts/generate_briefing_input.py
.venv/bin/python -m pytest tests/test_briefing.py::TestStrategyEvidence -q
```

Expected: 变异后 **FAILED**（`test_two_gates_are_independent` 断言 57.1 失败）；恢复后 5 passed。

⚠️ **`grep` 那步不能省** —— 变异没生效但测试仍绿，会被误判成「验证通过」。

### Step 8: 与真实库核对

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -c "
import sys; sys.path.insert(0, '.'); sys.path.insert(0, 'scripts')
import sqlite3, generate_briefing_input as m
conn = sqlite3.connect('file:hs300.db?mode=ro', uri=True)
for it in m.extract_picks_insight(conn, '2026-12-07')['strategy_mix']:
    print(it)
"
```

Expected（2026-12-07 实测值，5 行）：

```
回调买入  count=7 hist_n=3541 hist_win_rate=44.3 expectancy_pct=0.21  stable=False enough_samples=True  implied_stop_pct=4.8
动量突破  count=6 hist_n=1424 hist_win_rate=46.3 expectancy_pct=0.8   stable=False enough_samples=True  implied_stop_pct=8.86
均线突破  count=5 hist_n=688  hist_win_rate=40.8 expectancy_pct=-0.07 stable=False enough_samples=True  implied_stop_pct=None
MACD金叉  count=1 hist_n=166  hist_win_rate=50.6 expectancy_pct=0.55  stable=False enough_samples=True  implied_stop_pct=5.27
RSI超卖   count=1 hist_n=83   hist_win_rate=62.7 expectancy_pct=2.15  stable=True  enough_samples=False implied_stop_pct=8.22
```

### Step 9: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add scripts/generate_briefing_input.py tests/test_briefing.py
git commit -m "feat(briefing): 策略证据层接入凯利口径"
```

---
## Task 2: 渲染层 —— 策略证据表

**Files:**
- Modify: `static/js/briefing.js`（`renderInsight()` 内，指标条之后、今日亮点之前）
- Modify: `static/css/briefing.css`（新增 `.briefing-muted`）
- Test: `tests/test_briefing_frontend.py`

### Step 1: 写失败的测试

在 `tests/test_briefing_frontend.py` 末尾追加：

```python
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
        import subprocess
        r = subprocess.run(["node", "--check",
                            str(ROOT / "static" / "js" / "briefing.js")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
```

### Step 2: 跑测试确认失败

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing_frontend.py::TestStrategyEvidenceTable -v
```

Expected: 7 failed（表头 / `样本少` / `.briefing-muted` / 向后兼容机制都还不存在）。

### Step 3: 在 `renderInsight()` 里插入表格

找到 `static/js/briefing.js` 里这一行（约第 136 行）：

```javascript
  // 今日亮点（启用早已写好但从未使用的 .pick-card 样式）
```

在它**之前**插入：

```javascript
  // ---- 策略证据（凯利口径）----
  // 这是 strategy_mix 首次被渲染：它原本只进 prompt，读者一直看不见。
  // ⚠️ 不放 f*：当前 b/l 只有 2.5%-10.5%，凯利给的理论仓位会到 1756%，
  // 印出来一定会被误读成「满仓」。见 spec §4.1。
  const mix = pi.strategy_mix || [];
  if (mix.length) {
    html += '<h2 class="briefing-section__title">策略证据</h2>';
    html += '<div class="advice-table-wrap"><table class="advice-table"><thead><tr>';
    html += '<th>策略</th><th class="num">只数</th><th class="num">历史胜率</th>';
    html += '<th class="num">期望</th><th>稳定性</th><th class="num">建议止损</th>';
    html += '</tr></thead><tbody>';
    let pass = 0;
    for (const m of mix) {
      const e = m.expectancy_pct;
      const eText = e == null ? "—" : signed(e, 2) + "%";
      const eCls = e == null ? "briefing-flat" : pctClass(e);
      // 样本不足必须标出来：实测 RSI超卖是唯一「稳定」且期望最高的行，
      // 但它 n=83 < 150，不标注会被误读成最优。
      const thin = m.enough_samples === false
        ? ' <span class="briefing-muted">样本少</span>' : "";
      const stop = m.implied_stop_pct;
      const stopText = stop == null ? "—" : fmt(stop, 2) + "%";
      // 只显示破折号会被当成「缺数据」，必须解释它的含义。
      const stopAttr = stop == null
        ? ' title="负期望，按凯利口径不宜开仓"' : "";
      const stableText = m.stable ? "稳定" : "不稳定";
      if (e != null && e > 0 && m.stable === true && m.enough_samples === true) pass++;
      html += "<tr>";
      html += "<td>" + escapeHtml(m.strategy || "") + "</td>";
      html += '<td class="num">' + fmt(m.count, 0) + "</td>";
      html += '<td class="num">' +
              (m.hist_win_rate == null ? "—" : fmt(m.hist_win_rate, 1) + "%") + "</td>";
      html += '<td class="num ' + eCls + '">' + eText + thin + "</td>";
      html += "<td>" + escapeHtml(stableText) + "</td>";
      html += '<td class="num"' + stopAttr + ">" + stopText + "</td>";
      html += "</tr>";
    }
    html += "</tbody></table></div>";
    html += '<p class="briefing-fact">今日 ' + fmt(mix.length, 0) + " 个策略中 " +
            fmt(pass, 0) + " 个同时满足 <strong>正期望 ∧ 稳定 ∧ 样本充足</strong></p>";
  }
```

### Step 4: 加 CSS

在 `static/css/briefing.css` 的「空态」注释之前加：

```css
/* 「样本少」等弱化标注：不能抢眼，但必须看得见 */
.briefing-muted {
  font-size: var(--text-xs);
  color: var(--color-muted);
}
```

### Step 5: 跑测试确认通过

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_briefing_frontend.py -v
node --check static/js/briefing.js
```

Expected: 全部 passed；`node --check` 无输出（成功）。

### Step 6: 变异验证（强制）

把这段存成 `/tmp/mut_t2.py`：

```python
import io

p = "static/js/briefing.js"
s = io.open(p, encoding="utf-8").read()
old = "负期望，按凯利口径不宜开仓"
assert old in s, "变异目标没找到"
s = s.replace(old, "XX", 1)
io.open(p, "w", encoding="utf-8").write(s)
print("mutated")
```

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
cp static/js/briefing.js /tmp/js_task2.bak
.venv/bin/python /tmp/mut_t2.py
grep -c "负期望，按凯利口径不宜开仓" static/js/briefing.js || echo "变异生效（0 处）"
.venv/bin/python -m pytest tests/test_briefing_frontend.py::TestStrategyEvidenceTable -q
cp /tmp/js_task2.bak static/js/briefing.js
.venv/bin/python -m pytest tests/test_briefing_frontend.py::TestStrategyEvidenceTable -q
```

Expected: 变异后 FAILED（`test_none_stop_has_explaining_title`）；恢复后 7 passed。

### Step 7: 渲染实测（真实数据）

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python scripts/generate_briefing_input.py --db hs300.db --out /tmp/e2e
.venv/bin/python -c "
import json
d = json.load(open('/tmp/e2e/briefing-input.json'))
for it in d['picks_insight']['strategy_mix']:
    print(it)
"
```

Expected: 5 行，与 Task 1 Step 8 的预期值一致。

### Step 8: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add static/js/briefing.js static/css/briefing.css tests/test_briefing_frontend.py
git commit -m "feat(briefing): 渲染策略证据表"
```

---
## Task 3: Prompt —— 证据措辞 + 两条禁令

**Files:**
- Modify: `plugins/dsh-a-finder-sync/lib/briefing.js`（「选股解读」段）
- Test: `tests/test_plugin_cb_sync.py`

### Step 1: 写失败的测试

在 `tests/test_plugin_cb_sync.py` 末尾追加：

```python
def test_briefing_prompt_requires_evidence_language(project):
    """prompt 必须要求「证据质量」措辞，并禁止两种误用（spec §7）。"""
    source = """
const mod = await import("__BRIEFING_JS__")
const input = { date: "2026-12-07", is_trading_day: true,
  picks_insight: { total: 20, beat_market_pct: 94.1,
    strategy_mix: [{ strategy: "回调买入", count: 7, hist_n: 3541,
      hist_win_rate: 44.3, expectancy_pct: 0.21, stable: false,
      enough_samples: true, implied_stop_pct: 4.8 }] } }
const prompt = mod.buildBriefingPrompt(input, "/path/to/project")
process.stdout.write(JSON.stringify({
  hasExpectancy: prompt.includes("expectancy_pct"),
  hasStable: prompt.includes("stable"),
  hasStop: prompt.includes("implied_stop_pct"),
  forbidsPosition: prompt.includes("仓位建议"),
  forbidsFStar: prompt.includes("f*"),
  requiresSampleCaveat: prompt.includes("样本量不足"),
}))
""".replace("__BRIEFING_JS__", BRIEFING_JS.as_uri())
    got = _run_node(source, project)
    assert got["hasExpectancy"] is True, "prompt 未提及 expectancy_pct"
    assert got["hasStable"] is True, "prompt 未提及 stable"
    assert got["hasStop"] is True, "prompt 未提及 implied_stop_pct"
    assert got["forbidsPosition"] is True, "prompt 未禁止把期望换算成仓位建议"
    assert got["forbidsFStar"] is True, "prompt 未禁止编造 f*"
    assert got["requiresSampleCaveat"] is True, "prompt 未要求提样本量不足"
```

### Step 2: 跑测试确认失败

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/test_plugin_cb_sync.py::test_briefing_prompt_requires_evidence_language -v
```

Expected: FAIL（`forbidsPosition` / `forbidsFStar` / `requiresSampleCaveat` 为 False）。

### Step 3: 在 prompt 里追加要求

找到 `plugins/dsh-a-finder-sync/lib/briefing.js` 里这一行：

```javascript
    '   ⚠️ 若 unpriced > 0（部分票停牌无当日行情），要说明分母只算有行情的票。',
```

在它**之后**插入（注意用双引号写 JS 字符串，与文件里其余行风格不同但等价，
目的是让这段可以直接照抄，不涉及引号转义）：

```javascript
    "   可用 strategy_mix 里的 expectancy_pct / stable / enough_samples /",
    "   implied_stop_pct 描述「证据质量」（如「动量突破期望最高，但前后半段不稳定」）。",
    "   enough_samples 为 false 的策略必须说明「样本量不足」，不许只夸期望高。",
    "   ⚠️ 禁止把期望或建议止损换算成仓位建议（如「建议加到 X% 仓位」）——",
    "   期望是每笔平均收益的统计量，不是仓位。",
    "   ⚠️ 禁止编造 f* 或任何未在数据里给出的凯利数值。",
```

### Step 4: 跑测试确认通过

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
node --check plugins/dsh-a-finder-sync/lib/briefing.js
.venv/bin/python -m pytest tests/test_plugin_cb_sync.py -v
```

Expected: `node --check` 无输出；pytest 全部 passed（13 个）。

### Step 5: 变异验证（强制）

把这段存成 `/tmp/mut_t3.py`：

```python
import io

p = "plugins/dsh-a-finder-sync/lib/briefing.js"
s = io.open(p, encoding="utf-8").read()
old = "仓位建议"
assert old in s, "变异目标没找到"
s = s.replace(old, "XX", 1)
io.open(p, "w", encoding="utf-8").write(s)
print("mutated")
```

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
cp plugins/dsh-a-finder-sync/lib/briefing.js /tmp/prompt_task3.bak
.venv/bin/python /tmp/mut_t3.py
grep -c "仓位建议" plugins/dsh-a-finder-sync/lib/briefing.js || echo "变异生效（0 处）"
.venv/bin/python -m pytest tests/test_plugin_cb_sync.py::test_briefing_prompt_requires_evidence_language -q
cp /tmp/prompt_task3.bak plugins/dsh-a-finder-sync/lib/briefing.js
.venv/bin/python -m pytest tests/test_plugin_cb_sync.py::test_briefing_prompt_requires_evidence_language -q
```

Expected: 变异后 FAILED；恢复后 passed。

### Step 6: 打印真实 prompt 人工核对

把这段存成 `/tmp/show_prompt.mjs`：

```javascript
import { buildBriefingPrompt } from "./plugins/dsh-a-finder-sync/lib/briefing.js";
import { readFileSync } from "node:fs";
const input = JSON.parse(readFileSync("/tmp/e2e/briefing-input.json", "utf8"));
const p = buildBriefingPrompt(input, process.cwd());
console.log(p.slice(0, p.indexOf("数据：")));
```

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python scripts/generate_briefing_input.py --db hs300.db --out /tmp/e2e
node /tmp/show_prompt.mjs
```

Expected: 能看到新加的 6 行要求，原有 5 条要求均在，且未破坏 JSON schema 段。

### Step 7: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add plugins/dsh-a-finder-sync/lib/briefing.js tests/test_plugin_cb_sync.py
git commit -m "feat(briefing): prompt 要求策略证据措辞并禁止仓位换算"
```

---
## Task 4: 端到端验收 + 文档

**Files:**
- Modify: `CLAUDE.md`

### Step 1: 全量测试

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -m pytest tests/ -q
```

Expected: **995 passed，0 failed**。
（基线 982；Task 1 加 5、Task 2 加 7、Task 3 加 1。）

### Step 2: 端到端：f* 不得泄漏

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python scripts/generate_briefing_input.py --db hs300.db --out /tmp/e2e
.venv/bin/python -c "
import json
d = json.load(open('/tmp/e2e/briefing-input.json'))
mix = d['picks_insight']['strategy_mix']
print('策略数:', len(mix))
print('字段数:', len(mix[0]))
blob = json.dumps(mix, ensure_ascii=False)
assert 'f_star' not in blob, 'f* 泄漏到 payload 了！'
print('f* 未泄漏 OK')
"
```

Expected: `策略数: 5`、`字段数: 9`、`f* 未泄漏 OK`。

### Step 3: Flask 页面能渲染

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
.venv/bin/python -c "
import sys; sys.path.insert(0, '.')
from app import create_app
app = create_app('hs300.db', 10); app.config.update(TESTING=True)
r = app.test_client().get('/briefing')
print('status', r.status_code)
body = r.get_data(as_text=True)
print('has briefing-insight:', 'briefing-insight' in body)
"
```

Expected: `status 200`、`has briefing-insight: True`。

### Step 4: 更新 CLAUDE.md

在「每日简报」节的「简报的三块新数据」小节**之后**插入：

```markdown
### 策略证据层（2026-12-07 加）

`picks_insight.strategy_mix` 从「有数据但前端从不渲染」改为**渲染成表**，并接入
凯利口径的历史证据。每项 9 个字段：`strategy` / `count` / `avg_score` / `hist_n` /
`hist_win_rate` / `expectancy_pct` / `stable` / `enough_samples` / `implied_stop_pct`。

⚠️ **`f*` 故意不进 payload**。当前 `b`/`l` 只有 2.5%-10.5%，凯利给的理论仓位会到
**1756%**（实测 RSI超卖 f*=17.563），印在简报上一定会被误读成「满仓」。要展示的是
「证据质量 + 建议止损」，不是理论仓位。有测试断言 payload 不含 `f_star`。

⚠️ **两个门槛不能合并**：`HIST_MIN_SAMPLES`(30) 管 `hist_win_rate` 是否为 None，
`KELLY_MIN_SAMPLES`(150) 管 `enough_samples`。「胜率能给但期望不可信」是常见状态
（实测 RSI超卖 n=83 就是这样，前端会标「样本少」）。

⚠️ **`implied_stop is None` ⇔ 负期望**（17/17 逐策略核对零例外），所以
「建议止损 = —」就是「负期望，不宜开仓」，不需要额外字段来解释。

⚠️ **历史统计以 `kelly.kelly_params()` 为唯一来源**，不要在 `_strategy_mix` 里另写
SQL 算胜率（实测 `hist_n == kelly.n`、`hist_win_rate == round(p*100,1)` 完全等价，
重复实现只会让两处数字悄悄漂移）。

⚠️ **`generate_briefing_input.py` 现在 import 了 `kelly`，所以必须有 `sys.path` 兜底**。
以脚本方式运行（CI 就是这么调的）时 `sys.path[0]` 是 `scripts/`，仓库根不在路径上 ⇒
`ModuleNotFoundError`。本机 `.venv` 是 uv 建的会把项目根塞进 `sys.path`，
**pytest 全绿也测不出来**（见「坑 D」）。
```

### Step 5: 提交

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli
git add CLAUDE.md
git commit -m "docs(claude): 记录简报策略证据层与不放 f* 的原因"
```

---

## 附录 A: 为什么 `implied_stop` 越大表示「止损该放更宽」

`f*` 对 `l` **单调递减** ⇒ 解出的 `l*` 越大 = 止损该放更宽，不是收紧。
等价读法：`l*` 是「单笔亏损 = 仓位 × l* 恰好等于风险预算 1%」的宽度。
表格列名用「建议止损」而不是「止损上限」，就是为了避免读成方向约束。

## 附录 B: 本计划的实测基线（2026-12-07）

```
已判定样本 19,947 条；17 个策略；7 个正期望；
「正期望 ∧ 稳定 ∧ 样本充足」= 0 个。

凯利参数分布：
  b 范围  2.79% - 10.32%
  l 范围  2.49% - 10.48%
  f* 范围 -14.544 - 17.563   ← 所以不放 f*
  implied_stop 范围 3.06% - 8.86%（None ⇔ 负期望，17/17 零例外）

今日（2026-12-07）5 个策略：
  回调买入  7 只  n=3541  win=44.3%  E=+0.21%  stable=False enough=True  stop=4.80%
  动量突破  6 只  n=1424  win=46.3%  E=+0.80%  stable=False enough=True  stop=8.86%
  均线突破  5 只  n=688   win=40.8%  E=-0.07%  stable=False enough=True  stop=None
  MACD金叉  1 只  n=166   win=50.6%  E=+0.55%  stable=False enough=True  stop=5.27%
  RSI超卖   1 只  n=83    win=62.7%  E=+2.15%  stable=True  enough=False stop=8.22%
```

## 附录 C: 实施时容易踩的坑（本项目既有教训，逐条对应）

| 坑 | 后果 | 怎么避 |
|---|---|---|
| **脚本 import 仓库模块** | CI 直接 `ModuleNotFoundError`，本机测不出来 | Task 1 Step 3 的 `sys.path` 兜底 + Step 6 用干净解释器验证 |
| **变异替换串没匹配上** | 变异没生效、测试仍绿，被当成「验证通过」 | 每次变异后 `grep` 回读确认 |
| **用 `git checkout` 恢复变异** | 把本任务新增的代码一起回滚 | 一律 `cp x.bak x` |
| **`renderInsight` 直接拼模板字符串** | XSS 风险（`renderAdvice` 就是裸拼） | 新代码统一走 `escapeHtml()` |
| **把 `f*` 加回来「方便用户参考」** | 1756% 会被误读成满仓 | 测试断言 payload 不含 `f_star` |
