# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

`a-finder-cli` is an A-share (沪深300) stock picker, signal generator, backtester and trade-plan builder — both a CLI (`a-finder`) and a Flask web dashboard (`app.py`). Data sources: Eastmoney primary (constituents + `push2his` K-line) with Tencent `fqkline` 前复权 as auto fallback.

Python >=3.10, packaged with `uv` (`pyproject.toml` + `uv.lock`). Console script `a-finder` → `stock_cli:main`.

## Environment

```bash
uv venv && uv sync              # install
uv sync --reinstall             # recover if `a-finder` console-script missing
```

Direct (no uv): `python3 stock_cli.py <command>`.

## Common Commands

```bash
# Daily / interactive
uv run a-finder overview
uv run a-finder picks --top 5
uv run a-finder signals --code 600519
uv run a-finder ma-picks --top 20
uv run a-finder ma-picks --top 20 --ui        # Textual TUI
uv run a-finder buy-signals --top 30
uv run a-finder ui --top 10                   # TUI overview
uv run a-finder meta --code 600519 --db hs300.db

# Sync (Eastmoney → SQLite, default DB: hs300.db)
uv run a-finder sync-hs300-meta --db hs300.db
uv run a-finder sync-hs300-range --start 2025-01-01 --end 2026-03-12 --db hs300.db \
    --concurrency 6 --rate 8 --retries 4 --backoff 0.6
uv run a-finder sync-hs300-range ... --no-resume | --only-failed | --gap-fill | --retry-gaps

# 策略进化（交易计划已下线，见「已下线功能」一节）
uv run a-finder evolve

# 可转债策略（独立转债仓，不走 plan_builder）
uv run a-finder cb-picks --top 20 [--dry-run] [--weights a=0.5,b=0.25,c=0.25]
uv run a-finder cb-add 113059 --shares 50 --price 108.5
uv run a-finder cb-positions
uv run a-finder cb-alerts [--json]

# Backtest (CLI variant)
python3 ma_backtest.py --db hs300.db --top 10 --days 240 [--tune|--walk-forward|--robust|--search-weights|--search-quota]

# Tests
uv run pytest tests/                           # full suite
uv run pytest tests/test_plan_builder.py -k share_lots   # single test / filter

# Web dashboard / lifecycle (unified entry: bash a-finder.sh help)
bash a-finder.sh web {start|stop|restart|status}      # Flask on http://127.0.0.1:8000 (env: DB/PORT/TOP)
bash a-finder.sh daemon {start|stop|restart|status} [cli-args]
bash a-finder.sh sync-range 2025-01-01 2026-09-07 hs300.db --gap-fill
bash a-finder.sh sync-incremental hs300.db 15 picks --limit 100
bash a-finder.sh site [db] [top] [out] [--push] [--no-cb]  # 本地一键生成网站数据（同步+选股+可转债+导出+可选推送 gh-pages）
bash a-finder.sh cron                                  # launchd 入口（工作日 15:30 跑 site --push）
```

# 赞赏（打赏）功能（2026-11-05 加）

站点页脚有「☕ 赞赏支持」按钮 → 打开 Bootstrap 弹窗展示两张收款码：

    static/images/alipay-qr.jpeg   ← 支付宝  1156×1156
    static/images/wechat-qr.jpeg   ← 微信支付 387×387

组件：`templates/components/tip_modal.html`（`base.html` include，两页共用）
+ `static/css/app.css` 的 `.btn-tip` / `.tip-qr` / `.tip-badge-*`。

## ⚠️ 图片是**裁过的**，不是原海报（2026-11-05，用户要求不露昵称）

用户提供的是两张**竖版海报**（支付宝 1708×2560 / 微信 828×1124），底部印着
收款人昵称（「王二小(**鹏)」/「Faker(**鹏)」）。用户要求**不露昵称** ⇒
已裁成「**只有二维码 + 白边**」的正方形。

裁切方法与可验证性（没有 PIL，用 `sips` + numpy）：

    1. sips 转 BMP → 纯 numpy 解析（stdlib + numpy，不依赖 PIL）
    2. 用「某行/列的黑像素数 > 阈值」定位二维码边界框
       ⚠️ 阈值要收紧到**纯黑**（<60）：支付宝海报是深蓝背景（灰度≈106），
       用 110 会把整个蓝底当成二维码，检测出 1036×1813 的非方形框。
    3. 裁到「二维码 ± 白边」（支付宝 60px / 微信 25px），
       **边界落在二维码之外的白边里 ⇒ 二维码一个模块都没丢**。
    4. 回读校验：二维码边长与原始**完全一致**（1036 / 337），
       且留白区**深色像素数 = 0**（证明昵称确实被裁掉）。

`tests/test_tip_feature.py::TestQrImagesAreCropped` 锁死这条：
图片必须是正方形、边长 ≥300、且**不是**原海报尺寸（原尺寸是已知的白名单）。
占位测试已验证能抓到「把原海报塞回来」的回归。

## 两个坑（改这块前先读）

1. **`export_json.py` 必须拷 `static/images/`**。本地 Flask 直接读 `static/`，
   图片永远正常；静态站用的是导出时**拷贝**出来的 `site/static/`，漏拷就 404 ——
   **只在线上复现，本机测不出来**。所以 `tests/test_tip_feature.py` 里
   **真的跑一次 export** 校验图片落地 + 页面 `img src`（去掉 `?v=`）能解析。
2. **收款码按「宽度」控制，不要按高度限。**
   历史教训：**最初直接用原始长海报**（支付宝 1673×2507）配 `max-height:230px`，
   算下来真正的二维码只剩 **~85px**，手机根本扫不出来。
   现在图片已裁成正方形，`.tip-qr{width:100%;max-width:300px;height:auto}`
   + 弹窗 `modal-lg` + 小屏 `col-12 col-sm-6` 叠一列 ⇒ 二维码约 **267px**；
   每张还包了 `target="_blank"` 可点开原图。测试锁死「不许回退 max-height」。

## 图片别压缩

裁切后是 **324 KB / 113 KB**（合计约 437 KB；原海报是 339 KB / 120 KB）。
像素少了 3 倍但字节省得不多 —— 二维码是高频细节，压缩率本来就低。
**不要再压**，压糊就扫不出来。用 `loading="lazy" decoding="async"` 避免拖慢首屏
（弹窗默认隐藏，浏览器不会立刻加载）。

# 已下线功能：交易计划 / 持仓组合 / 决策台（2026-11-05，用户要求）

**用户原话**：「去掉 持仓组合 和 交易计划 功能，下线相关数据」。
澄清后追加确认：**决策台（/decide）一起下线**；数据「停止产出 + 清空表，保留表结构」。

## 现在站点只剩两个页面

| 页面 | 路由 | 状态 |
|---|---|---|
| 每日机会 | `/` | ✅ 保留 |
| 可转债 | `/cb` | ✅ 保留 |
| ~~交易计划~~ | ~~`/plan`~~ | ❌ 已删（路由 404） |
| ~~持仓组合~~ | ~~`/portfolio`~~ | ❌ 已删（路由 404） |
| ~~决策台~~ | ~~`/decide`~~ | ❌ 已删（路由 404） |

## 数据：清空但**保留表结构**

`db/migrations/2026_11_05_remove_plan_features.sql` 清空三张表：

    trade_events     → 0
    open_positions   → 0
    trade_plan      → 0   （清理前 43,627 行）

**为什么用迁移而不是手工 DELETE**：CI 的谱系库（Release `db-lineage` 上的
`hs300.db.gz`）也会执行这个迁移一次（`_applied_migrations` 记账），
否则 CI restore 回来的旧库会一直带着这些行 —— 删了本地等于白删。

**没有动的**：`daily_prices` / `daily_picks`（行情与选股，站点还在用）、
`pick_outcomes`（`/api/stats` 还在用）、`cb_*`（可转债还在）、
`real_positions` / `real_cb_positions`（D1 才是真相源，本地本就是空表）。

## 代码改动清单（恢复时按这个反向加回来）

- **`app.py`**：删 `/plan` `/portfolio` `/decide` 三个页面路由 +
  `/api/plan/*`（5 个）、`/api/portfolio/*`（3 个）、`/api/decide/*`、`/api/holdings`、
  `/api/plan/build`；`/api/dashboard` 改成只返回 `last_refresh` + `cb`。
  771 → 349 行，只剩 12 个路由。
- **`export_json.py`**：停掉 `plan-*.json` / `plan-dates.json` / `decide-*.json` /
  `holdings.json` / `data/portfolio/` / `plan.html` / `portfolio.html` / `decide.html` 的产出。
  ⚠️ **仅「不再生成」是不够的** —— 老产物会留在 `site/` 被一起推上 gh-pages，
  站点等于没下线。所以 `_cleanup_stale_date_files()` 现在会**主动删除**这些
  （见 `OBSOLETE_DATA_GLOBS` / `OBSOLETE_DATA_DIRS` / `OBSOLETE_PAGES`）。
  实测一次导出清掉 **555 个**旧文件。
- **`cli_layer.py`**：删 `plan` 子命令（`build` / `build-all` 及其 handler）。
- **模板/前端**：删 `plan.html` `portfolio.html` `decide.html`；
  删 `static/js/{plan,portfolio,decide,decide_compare,decide_export}.js`；
  `nav.html` 只留两个入口；`api.js` 删对应函数。
- **`a-finder.sh`**：删 `cmd_plan` / `cmd_plan_all` / `cmd_daily_plan` / `cmd_portfolio`
  及其 dispatch；`cmd_site` / `cmd_refresh` 不再跑 `plan build*`。
- **`deploy-site.yml`**：`选股 + 计划 + 组合 + 可转债` 步骤改名，去掉三条 `plan build*`。
- **`scripts/audit_coverage.py`**：**关闭 L3（计划）体检**。
  ⚠️ 不改的话**每个交易日都会报「缺档位」**（表已清空）⇒ daily-audit 每晚必红。
- **`scripts/repair_gaps.py`**：删 `_plan_l3` / `_backfill_cmd`，
  `_plan_l1` / `_plan_l2` 不再连带 `plan build*`。
  `side_effects`（open_positions/trade_events 行数变化）机制**保留** ——
  将来任何会写这两张表的修复动作仍需靠它暴露「数字自己变了」。

## 测试

删除 9 个只测已删接口的文件（`test_api_portfolio` / `test_cli_plan` /
`test_cli_plan_portfolio` / `test_decide*` / `test_export_portfolio` /
`test_integration_plan` / `test_web_plan`）；改写 `test_audit_coverage`（L3 不再报）、
`test_repair_gaps`（无 L3 动作）、`test_export_static`（断言下线产物**不存在**）。
**823 passed**。

## 遗留 / 未做（恢复或后续处理时注意）

1. **`worker/index.js` 的 `/api/decide/*` 仍在线**（D1 里的 `real_positions` 是用户
   自己录入的真实持仓，与本次删除的派生数据无关）。站点已无页面调用它，
   但 API 本身仍可访问。要彻底下掉需改 `worker/**` 并重新部署 Worker。
2. **刷新按钮变成「无页面挂着」**：`/api/refresh` + 本机 `refresh_agent.py` 这套
   基础设施保留（它原本挂在决策台页面上）。`api.js` 仍导出 `fetchRefresh` 系列，
   将来重新接入时直接用。
3. **`cb.html` 的「刷新」按钮没有 `show_write_controls` 服务端守卫**
   （既有问题，与本次下线无关）：静态站靠 `api.js` 用 JS 隐藏 `.write-control`，
   属于「假隐藏」。`picks.html` 的写入控件是有服务端守卫的。
4. **库里的库内模块没删**（`plan_builder.py` / `decide_service.py` /
   `db_repository` 里的 plan 函数 / `shared_lib/plan_rows.py`）：
   它们不再被页面调用，但保留着可降低回滚成本。要彻底删需连带清理引用与测试。

# 已下线功能：ETF 资金看板（2026-12-06，用户要求）

**用户原话**：「下线 etf 模块」。澄清后确认：**连页面带数据一起下**（不是只停产出），
并接受每日简报少掉 ETF 派生内容。

## 删掉的东西

| 类别 | 内容 |
|---|---|
| 页面 | `templates/etf.html` |
| 前端 | `static/js/etf-dashboard.js`、`static/css/etf-dashboard.css` |
| 依赖 | `static/vendor/echarts.min.js`（1.07 MB，**只有 ETF 页在用**） |
| 路由 | `/etf` + `/api/etf/{islands,themes,cumdays,theme-cum,theme-minutes,theme-indices,meta}` |
| 抓取 | `scripts/fetch_etf_dashboard.py` |
| 数据 | `data/etf/*.json` |
| 流水线 | `a-finder.sh site` 的 ETF 抓取步骤 + `--no-etf`（**5 步回到 4 步**） |
| 插件 | `etf` 参数、状态行 ETF 段、`readEtfLatestDate()`（`dsh-a-finder-sync`） |
| 测试 | `tests/test_etf_dashboard.py`（41 用例） |

## 每日简报的连带影响（**改简报前必读**）

简报原有三块内容全部来自 ETF 快照 `data/etf/islands.json`，已一并移除：

- 「盘中资金流」`intraday` → 现在恒为 **`null`**
- 「板块净流入 Top3」`sectors` → 现在恒为 `{top_inflow: [], top_outflow: []}`
- 「放量事件」`recent_events` → 现在恒为 `[]`

`scripts/generate_briefing_input.py` 原本在 islands.json 缺失时 **`raise FileNotFoundError`**
（硬失败），现在改为**不依赖任何外部看板**：日期只取 `MAX(daily_prices.trade_date)`，
选股建议与转债建议照旧从 SQLite 读。

前端 `briefing.js`：三者都空时**整块不渲染**（不是留一句「暂无盘中数据」占版面）。
插件 prompt：明确「intraday 为 null ⇒ intraday_nodes 输出 `[]`，**不要编造**资金流」。

⚠️ **不要为了「填满这三块」再去接外部看板** —— 那等于把 ETF 模块悄悄装回来。

## 老产物必须主动删（否则等于没下线）

`export_json.py` 已把 ETF 产物登记进三个清理常量：

```python
OBSOLETE_PAGES       += ("etf.html",)
OBSOLETE_DATA_DIRS   += ("etf",)          # data/etf/
OBSOLETE_STATIC_FILES = ("js/etf-dashboard.js",
                        "css/etf-dashboard.css",
                        "vendor/echarts.min.js")
```

`OBSOLETE_STATIC_FILES` 是**这次新加的第三类**：导出把 `static/` 按目录拷到
`site/static/`，源文件删了**不会**让 `site/static/` 里的旧副本消失 ——
不显式删就会在 gh-pages 上留一份 1 MB 的 echarts + 整页看板 JS。

## ⚠️ 下线后「线上还能访问」要分三层查（2026-12-07 实证）

删了仓库里的文件**不等于**用户访问不到了。三层各有一票否决权，排查必须按序：

| 层 | 怎么查 | 已删干净的表现 |
|---|---|---|
| ① 本地 `site/` | `ls site/static/js/etf-dashboard.js` | 不存在（导出的清理逻辑负责） |
| ② `gh-pages` 分支 | `git cat-file -e origin/gh-pages:<path>` | 报错（用 `OBSOLETE_*` 主动删过） |
| ③ **Cloudflare 边缘缓存** | 见下面的 cache-bust 判据 | 裸 URL 与 `?cb=随机` **都** 404 |

③ 最容易漏判 —— **CI/部署是对的，但边缘还在发旧文件**。
2026-12-07 实测：etf 三个静态资源 ①② 都干净（gh-pages 已无、GitHub Pages CDN 404），
但 `https://ycu.space/static/js/etf-dashboard.js` 仍返回 **200 + 46 KB 真内容**。

### 判据：加随机参数能区分「缓存」与「没删掉」

```bash
curl -s -o /dev/null -w '%{http_code}\n' \
     https://ycu.space/static/js/etf-dashboard.js              # 200 ← 命中缓存
curl -s -o /dev/null -w '%{http_code}\n' \
     'https://ycu.space/static/js/etf-dashboard.js?cb=zz9x7'   # 404 ← 直连源站
curl -sI https://ycu.space/static/js/etf-dashboard.js \
     | grep -i cf-cache-status                                 # REVALIDATED
curl -sI 'https://ycu.space/static/js/etf-dashboard.js?cb=zz9x7' \
     | grep -i cf-cache-status                                 # BYPASS
```

- **裸 URL 200 而 `?cb=` 404 ⇒ 纯边缘缓存问题**，源站是对的，不要再改代码/重新部署。
- 两者都 200 ⇒ 部署里真有这文件，回去查 ② 与 `OBSOLETE_*`。
- 注意 `cache-control: must-revalidate` **不代表**会及时清掉：实测超过 1 天仍在发。

### 清理（需要 Cloudflare 凭据，本机当前没有）

按代价从低到高：

1. **Dashboard → Caching → Purge Cache → Purge by URL**（3 个 URL 即可），或 Purge Everything。
2. **API**（需要 token 带 `Cache Purge` 权限）：
   ```bash
   curl -X POST "https://api.cloudflare.com/client/v4/zones/$ZONE_ID/purge_cache" \
     -H "Authorization: Bearer $CF_TOKEN" -H 'Content-Type: application/json' \
     --data '{"files":["https://ycu.space/static/js/etf-dashboard.js", ...]}'
   ```
3. **等到自然过期** —— 不可靠（`must-revalidate` 实测 >1 天未清）。

⚠️ **本机做不了这件事**：没装 wrangler、无 `CLOUDFLARE_*` 环境变量、
无 `~/.wrangler` 凭据，且原 OAuth token 已于 2026-11-09 过期。
`deploy-worker.yml` 用的是 GitHub Secrets 里的 `CLOUDFLARE_API_TOKEN`
（仅 Workers Scripts + D1 权限，**不含 Cache Purge**），拿不到也用不了。

### 影响面（**不只是静态文件** —— 页面本身也在线）

2026-12-07 全量扫描（bare / `?cb=` 双测），**5 个 URL 仍返回 200**，源站全部 404：

| URL | 这是什么 | 严重度 |
|---|---|---|
| `/etf` | **ETF 看板页面本身**（12 KB，title「ETF 资金看板」） | ⚠️ **功能性** —— 用户仍能打开已下线页面 |
| `/data/etf/islands.json` | 该页的数据源 | ⚠️ **功能性** —— 页面有数据，可能基本可用 |
| `/static/js/etf-dashboard.js` | 页面脚本（46 KB） | 外观 |
| `/static/css/etf-dashboard.css` | 页面样式 | 外观 |
| `/static/vendor/echarts.min.js` | 图表库（1.1 MB） | 外观 |

已正确 404 的（不必管）：`/etf.html`、`/plan`、`/portfolio`、`/decide`、
`/data/holdings.json`、`/data/plan-dates.json`、`/data/etf/themes.json`、`/api/etf/*`。

> ⚠️ **早前我说「纯外观、3 个静态文件」是低估了**。真正的问题是
> `/etf` 页面 + `islands.json` 仍可访问 ⇒ **「下线 etf 模块」在用户视角并未完成**。
> 排查下线类需求时**必须把页面 URL 和数据 JSON 一起扫**，只看 `static/` 会漏掉最要紧的。

### 自然过期时间

`/etf` 与 `islands.json` 的响应头：`cache-control: public, s-maxage=604800`（7 天）、
实测 `age: 111542`（约 31 小时）⇒ **约 5.7 天后自动失效**，无需人工干预也能自愈。
但在这之前页面一直可用，所以想立刻下线就得 purge。

## 恢复时按这个反向加回来

1. 从 git 恢复上个提交之前的 `templates/etf.html` / `static/js/etf-dashboard.js` /
   `static/css/etf-dashboard.css` / `static/vendor/echarts.min.js` /
   `scripts/fetch_etf_dashboard.py` / `tests/test_etf_dashboard.py`
2. 恢复 `app.py` 的 `/etf` 与 `/api/etf/*` 路由（参考 git history）
3. 恢复 `export_json._export_etf_data()` 与 `export()` 里的 etf.html 分支，
   并把 `etf.html` / `etf` / 三个静态资源**从** `OBSOLETE_*` 里移除
4. 恢复 `base.html` 的 css link、`nav.html` 的入口、`api.js` 的 fetchEtf*
5. 恢复 `a-finder.sh` 的第 3 步与 `--no-etf`（4 步 → 5 步，注意同步改测试里的步骤断言）
6. 恢复插件 `etf` 参数（sync.js / index.js / client.js / README）
7. 恢复 `generate_briefing_input.py` 的三个 extractor 与 `etf_dir` 参数

# 每日简报（2026-11-25 新增）

站点 `/briefing` 页面，以时间流方式呈现每日市场简报（选股买入建议 + 可转债建议/预警）。

> ⚠️ 2026-12-06：**ETF 资金看板已下线**（见「已下线功能：ETF 资金看板」一节）。
> 简报原有的「盘中资金流 / 板块净流入 Top3 / 放量事件」三块随之下线，
> 现在 `intraday` 恒为 `null`、`sectors` 与 `recent_events` 为空结构。
> 前端在三者都空时**整块不渲染**；插件 prompt 要求 `intraday_nodes` 输出 `[]`。

## 数据流

```
a-finder.sh site [5/5] → scripts/generate_briefing_input.py → data/briefing-input.json
DSH 插件 performSync 完成 → deliverBriefingTask → agent 生成叙事 → site/data/briefing-YYYY-MM-DD.json
前端 /briefing → 读 LLM 版（优先）或 input 兜底版
```

- **briefing-input.json**：Python 侧确定性提取（picks 买入建议、cb alerts）；ETF 派生三项已下线为空结构
- **LLM 叙事**：插件投递 one-shot prompt 到 DSH 会话，agent 生成 JSON 写回 site/data/
- **兜底**：无 LLM 文件时前端用 input 数据 + 规则短句渲染（italic muted 风格）
- **非交易日**：input 里 `is_trading_day: false`，插件不投递

## 简报的三块新数据（2026-12-07）

ETF 下线后简报曾只剩买卖建议表（而这两块在 `/` 与 `/cb` 页面本就有）⇒ 简报失去
独立信息价值。现在用「**相对表现**」替代已下线的 ETF「绝对量」数据，三块全部只读
已有表（`daily_prices` / `daily_picks` / `pick_outcomes`），零联网：

| 块 | 内容 | 来源 |
|---|---|---|
| `market_overview` | 涨跌家数、均幅、中位数、6 档分布、成交额/前 20 个交易日均量 | `daily_prices` |
| `picks_insight` | 跑赢大盘比例、超额收益、当日上涨占比、策略分布×历史胜率 | `daily_picks` + `daily_prices` |
| `track_record` | 近 30 个交易日的已判定样本命中率与均收益 | `pick_outcomes` |

**核心叙事**（2026-12-04 实测）：大盘 −1.87%、207 家下跌 / 91 家上涨，
而选股榜 17 只有效样本中 **16 只跑赢大盘（94.1%）、15 只上涨（88.2%）**。

### 策略证据层（2026-12-07 加）

`picks_insight.strategy_mix` 从「有数据但前端从不渲染」改为**渲染成表**，并接入
凯利口径的历史证据。每项 9 个字段：`strategy` / `count` / `avg_score` / `hist_n` /
`hist_win_rate` / `expectancy_pct` / `stable` / `enough_samples` / `implied_stop_pct`。

⚠️ **`f*` 故意不进 payload**。当前 `b`/`l` 只有 2.5%-10.5%，凯利给的理论仓位会到
**1756%**（实测 RSI超卖 f\*=17.563），印在简报上一定会被误读成「满仓」。要展示的是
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

### ⚠️ 三个易错点（改这块前必读）

1. **停牌股必须排除**。12-04 有 3 只票的最新行情停在 11-27（停牌/退市，其中
   600570 是 rank=1）。它们计入 `total`/`unpriced`，但**不**计入 `priced` /
   `beat_market` / `positive_pct` / 各均值 ⇒ 否则指标虚高。
   （`daily_picks.buy` 用的是它们最后一根 K 线的收盘价，这是正确行为。）
2. **命中率按 `outcome_pct` 符号算，不按 `exit_reason` 分类**。`time`（10 日到期）
   出场占样本 62%，且是赢家的聚集地（胜率 54.2%）⇒ 分类统计会得出错误结论。
   同凯利那轮的坑。
3. **样本不足时 `hist_win_rate` 置 `None`（不是 0）**。0 会被 LLM 当成「这个策略
   很差」并写进叙事。阈值 `HIST_MIN_SAMPLES = 30`。

### ⚠️ 板块分析做不了（别加）

`fundamentals.sector` 仅 18/301 有值、`hs300_metadata.industry` 为 **0/331**
（全空串）⇒ 没有任何行业分类数据。prompt 里明确禁止 LLM 写板块归因
（`禁止写板块/行业结论`）—— 写了就是编造。

### ⚠️ `track_record` 的命中率是负期望（真实数据）

2026-12-04 实测：近 30 个交易日 2,462 个已判定样本，命中率 **37.8%**、
均收益 **−0.0082%**。这是**真实数据，不是 bug**。prompt 要求
「若命中率低于 50%，如实说，不要粉饰」—— **别在实现时把它「修好看」**，
那等于让简报撒谎。简报的价值恰恰是同时呈现优势与短板。

### 新增/改动清单

- `scripts/generate_briefing_input.py`：新增 `extract_market_overview` /
  `extract_picks_insight` / `extract_track_record` + `_recent_trade_dates` /
  `_strategy_mix`；**`build_briefing_input()` 的 return dict 必须包含三个新键**
  （⚠️ 实施时漏过这一步 —— 单测直接调 extractor 全绿，但整条链断掉。
  现在有 `tests/test_briefing.py::TestBriefingInputWiring` 锁死）。
- `static/js/briefing.js`：新增 `renderOverview` / `renderInsight` /
  `bucketMid` / `escapeHtml`；启用早已写好但从未使用的 `.pick-card` 样式。
- `plugins/dsh-a-finder-sync/lib/briefing.js`：prompt 改为两段式
  （市场概况 + 选股解读）；`validateBriefingOutput()` **只放宽不收紧**
  （新字段可选，旧文件仍合法）。
- 类名迁移：`etf-tag`/`etf-up`/`etf-down`/`etf-flat`/`etf-source` →
  `briefing-*`（**修 ETF 下线时引入的样式回归**，影响面仅简报页）。
- `templates/briefing.html` + `date_filter` 组件：可回看历史简报。

## 关键文件

- `scripts/generate_briefing_input.py`：数据提取（含三块新数据）
- `plugins/dsh-a-finder-sync/lib/briefing.js`：prompt 构造 + 校验 + Schedule 投递
- `static/js/briefing.js` + `static/css/briefing.css`：前端渲染（市场概况/选股解读/亮点）
- `templates/briefing.html`：页面模板
- `tests/test_briefing.py` / `tests/test_briefing_frontend.py`：数据层 + 前端回归锁

## 不做的事

PDF/图片导出、推送通知、多语言、自定义模板、实时盘中更新。

# CI 自动部署（deploy-site.yml）
- `.github/workflows/deploy-site.yml`：A 股交易日 15:30 北京（07:30 UTC）自动
  同步→选股→计划→组合→转债→导出→部署 gh-pages。用 chinese_calendar 判交易日，
  数据源多源降级（SourceHealthTracker），同步/转债失败容忍（缓存兜底）。
  手动兜底：GitHub Actions 页面的 workflow_dispatch。
- **增量同步做了三件事保证「准 + 快」**：
  1. 缺口按**真实交易日历**判定（`chinese_calendar` → `market_calendar.trading_days` →
     `sync_service._build_missing_segments`）：只有 A 股真正开市的日期才算应有数据，
     长假不再反复回补；调休补班的周末不算（同步侧传 `include_known_weekend=True`，
     库里已有该日数据时才认）；相邻缺失点合并成一段。
     日历不可用时回退到「市场日历（库里已有日期）+ 尾部窗口」。
  2. 日常窗口只补最近 60 天（冷启动 **450 天**，见「两谱系分叉」一节），并发/限流下调到 6/6、重试 2 次；
     同步后跑 `scripts/ci_check_data.py --prices-only` 校验，未落地就隔 120s 重试，
     最多 3 轮 —— 数据源 15:30 后才出数的情况能自动等到。
  3. `pick_history` 在同步后以 `--no-sync` 运行，避免内部再跑一遍增量同步（纯浪费配额）；
     计划日期对齐 `MAX(daily_prices.trade_date)` 而不是硬编码今天，绝不生成空计划。
- **数据门禁**：部署结束后再跑一次 `scripts/ci_check_data.py`（行情最新日/覆盖股票数/
  选股日期/计划日期），不达标则 workflow 变红（站点仍按最新可得数据发布，对用户可用）。
  部署/缓存/导出步骤带 `always()`，前面失败也照常发布。
- **补救跑 / 密集排班**：07:30–09:00 UTC 每 15 分钟一班（共 8 个 cron）。
  起因是实测 GitHub schedule 对本仓库不可靠：10-26 的 07:30 那班延迟到 14:27 UTC
  才跑，10-27 的三班**一次都没触发**。密集排班后，队列延迟只要影响其中一班即可；
  已发布当天的班由 freshness 步骤秒退（不浪费 CI 分钟与数据源配额）。
- **触发链的三个独立腿**（都不可靠时要互相兜底）：
  1. GitHub schedule（上面那 8 个 cron）
  2. Cloudflare Workers Cron 07:35 / 08:35 UTC 发 workflow_dispatch
     —— **需要仓库 secret `GITHUB_DISPATCH_TOKEN`**（fine-grained PAT，权限
     Actions: Read and write）；没配之前这条腿是空的
  3. 本机 launchd：`bash a-finder.sh fallback`（只有线上落后才本地跑并 push）
- **排查「页面数据没更新」的顺序**：① 查 Actions 里 deploy-site 有没有 run
  （没有 = schedule 没触发，GitHub 队列问题）→ ② 查 run 日志里 `数据来源` 与门禁结果
  → ③ 查线上 `data/dates.json` 的最新日期 → ④ 手动 `bash a-finder.sh fallback` 兜底。
- GitHub schedule 高负载会延迟/丢弃，有四重保险：备用 cron 07:45 UTC、
  Cloudflare Workers Cron **07:35 与 08:35 UTC 各一次**兜底发 workflow_dispatch
  （`worker/index.js` 的 `scheduled` handler，需 secret `GITHUB_DISPATCH_TOKEN`
  ——fine-grained PAT 仅授本仓库 Actions: Read and write；手动验证：
  POST /api/decide/dispatch-test）、手动 workflow_dispatch。
- **失败通知**：deploy-site 末尾有 `if: failure()` 步骤，配置仓库 secret `NTFY_TOPIC`
  （ntfy.sh 主题名，浏览器/App 订阅即可）后失败会推送；未配置时写 Step Summary 并保持
  run 变红。也可用 GitHub 自带「Notifications → Actions → 仅失败时发邮件」。
- ~~`hs300.db` 缓存 key 按 `run_id` 唯一~~ —— 2026-11-04 起谱系改走 Release 资产，
  不再有 key/restore-keys 语义，所以这条**只对历史方案有效**，别再照着改。
- **每周体检 + 自愈 + 备份**（`gap-heal.yml`，周日 10:00 北京）：`scripts/check_gaps.py`
  扫最近 30 个交易日覆盖度 → `sync-hs300-range --gap-fill` 补抓 → 再扫一次（仍有缺口则红）
  → 顺手把 `hs300.db` 压成 artifact（90 天），缓存丢失时可秒恢复不必重抓 450 天。
- **本地兜底（可选，第三条腿）**：`bash a-finder.sh fallback` 过了 **deadline（默认 17:00
  北京）** 且线上仍落后，才本地跑 `site --push`（`scripts/needs_fallback.py --deadline`）；
  `bash a-finder.sh fallback-install` 生成 launchd plist（工作日 17:10），按打印的命令
  装到 `~/Library/LaunchAgents`。站点域名是 **ycu.space**（github.io 路径已 404）。
  手动早于 deadline 补跑用 `--force` 绕过。**deadline 是防双写分叉的关键**：CI 在
  15:30–17:00 有 8 个班次，本地抢跑会让 CI 以为「已发布」而跳过同步。
- 本地 `a-finder.sh site --push` 已由 CI 接管；本地 cron（无条件跑）应停用，
  用上面的 `fallback`（有条件）替代，避免与 CI 双跑。
- **本地 hs300.db 与 CI 的库会分叉，这是预期行为**：CI 每天跑 `plan build-all` 所以档位
  （10W…50W）行是最新的；本地只跑 `plan build`（写 `default` 档），档位行可能停在很久以前。
  排查「组合页/日期筛选看不到近期日期」时先看本地库的 `MAX(plan_date) WHERE portfolio!='default'`，
  不要当成 bug。线上数据以 CI 为准，本地只用于调试。
- **⚠️ 但「线上站点由 CI 发布」是错的（2026-10-29 查明）**：`git log origin/gh-pages` 只有
  一个提交 `update site data 2026-10-27-20:26` —— 这个 message 格式来自
  `a-finder.sh:157` 的 `git commit-tree`（**本地**发布路径）；CI 的
  `peaceiris/actions-gh-pages` 用的是 `"site: 自动更新 <date>"`，格式不同。
  ⇒ **站点一直由本地库发布，CI 缓存库是另一条谱系**，两边独立漂移。
  更坑的是 `export_json.py` 只从 `daily_picks`/`trade_plan` 出 JSON、**不看
  `daily_prices`**，所以「站点页面正常」**不能**证明 CI 库的行情齐全。
  推论：排查数据问题要分别看两个库，别拿站点当 CI 库的健康证明。

## 两谱系分叉：已修的根因与现在的不变量（2026-10-29）

根因只有一句话：**CI 的同步判据读错了对象** —— 它读「线上站点有没有今天」，
但站点可以被本地发布，而 `dates.json` 又只反映 `daily_picks`/`trade_plan`、
**不看 `daily_prices`**。于是本地先发布 → CI 判 skip → 跳过同步也跳过缓存保存
→ CI 行情谱系冻结（断在 2026-10-13），两个库持续分叉。

现在的不变量（改这块代码前先读懂，别再退回）：

1. **同步判据 = CI 自己的库**。`deploy-site.yml` 的 freshness 用
   `scripts/db_freshness.py --db hs300.db`，落后按**交易日**算（不是自然日）。
   退出码：0 新鲜 / 1 可增量补 / 2 无库 / 3 **陈旧谱系**（落后 > 3 个交易日 →
   冷启动 **450 天**窗口重建，别指望每天补一点）。
2. **Restore 必须在 freshness 之前**。判据要读自己的库，就得先把库恢复出来。
   顺序反了就只能读线上站点 —— 那正是事故本身。
3. **`skip_sync` 与「要不要发布」分开决策**。混成一个 skip 会导致：
   库已新鲜但线上缺当天 → 所有人都跳过 → 当天没人发布。
   所以另有 `site_stale`（线上缺当天就仍要发布）。
4. **谱系存储已换成 GitHub Release 资产，不再用 `actions/cache`（2026-11-04）**。
   原因：`actions/cache` 在本仓库**双向都不工作** —— `Post Save` 与 `Post Restore`
   一直 `skipped`，条目永久停在 10-27/10-29 两条 **5.2 MB** 的残库；
   实测缓存总用量才 **~200 MB / 10 GB**，所以**不是配额问题**。后果是
   gap-heal 拿到**空库**：体检 30 天全 0 只、补抓后历史深度 0 根，
   而步骤只显示一个 `failure`，根因完全不可见。
   - 存储：**Release tag `db-lineage`** 上的两个资产 —— `hs300.db.gz`（gzip）+
     `lineage-meta.json`（最新行情日 / 历史深度 / 交易日数 / `lineage_ok`）。
     单一名义资产 + **覆盖**语义，不再有「哪个 run 的 key 最新」这种隐式规则。
   - 读写：`scripts/db_lineage.py {restore,save,show}`（纯 stdlib + REST API，
     需要 `contents: write`，四个 workflow 都已改）。`restore` 无资产时返回 **rc=2**
     （= 正常冷启动，不要判红）。
   - **单调性守卫**：`decide_save()` 在写入前比对线上 meta —— 本地最新日比线上旧、
     或历史更浅，就**拒绝覆盖**。`actions/cache` 是无条件 last-writer-wins，
     谱系回退正是这么来的。
   - **不合格的库绝不覆盖谱系根**（等价于原来的 `degraded-` 前缀隔离）：
     各 workflow 把「体检干净 / `prices_ok` / `clean` / lag==0」作为 `--lineage-ok`。
   - 存之前仍要**瘦身**（`scripts/slim_db_for_cache.py`，四个 workflow 都有）：
     `trade_plan`（含索引）占全库 **94%**，而它是**派生表**（`daily_picks` +
     `daily_prices` 可重算，CI 每次跑 `plan build-all --backfill`）。
     **`daily_prices` / `daily_picks` 一行都不动** —— 行情必须全留，
     `pick_history` 按每只票 221 根 K 线过滤。窗口 ≥ 45 天（审计窗口 30 天 + 余量）。
   - ⚠️ 瘦身**必须原地**（文件名仍是 `hs300.db`）：下游与 `db_lineage save`
     都按固定文件名找库，换名字早晚漏一处 ⇒ 表现为「库里没数据」。
   - **⚠️ `trade_plan` 会被回补撑大（2026-11-05 实测）**：
     `plan build-all --backfill` **逐轮追加**、每轮用不同的 `params_hash`，
     于是同一个 `(日期, 档位, code)` 有**多条**行 —— 一个交易日能到 5000 行。
     本机实测 **1,276,354 行 / 499 MB**（264 个交易日 × 11 档位）。
     清理：`scripts/clean_trade_plan_rounds.py`（按**代码库自己的** canonical 规则
     `db_repository.canonical_plan_round` 保留每个 `(日期,档位)` 的 canonical 轮次）
     → **43,621 行 / 47 MB**（VACUUM 后）。
     - 安全性：canonical 轮次本来就是「行数最多」⇒ 删掉别的轮次**不改变**
       canonical 轮次是谁 ⇒ **读路径结果不变**（已对全部 2904 个组合校验 0 处不一致）；
       且它是**派生表**，丢了能由 `plan build-all --backfill` 重算。
     - ⚠️ **清理不能替代读路径去重**：下一轮回补又会长出多行，
       所以「库里少存 + 读时也去重」**两处都要做**。
     - ⚠️ 脚本与 `db_repository.canonical_plan_round` **必须同规则**，
       否则「脚本以为该留的被删了，读路径改选另一轮 ⇒ 前端数据悄悄变了」。
       有测试交叉校验（`tests/test_clean_trade_plan_rounds.py`）。
5. **本地兜底只在「CI 已经放弃」时动手**：过了 deadline（默认 17:00 北京）
   线上仍落后才算数。本地抢跑本身就在制造分叉。
- **（历史）缓存 key 必须带 run_id**：这条只适用于已经弃用的 `actions/cache` 方案
  （固定 key 会让缓存永久冻结，2026-10-26 的 `hs300-db` 就是这样）。
  2026-11-04 起谱系改走 Release 资产，**key 语义不复存在**；
  但仍保留「谱系孤儿 → 冷启动」的判据：`db_freshness` 的 rc=3 与
  `--min-history-bars 221`，落在新方案里就是「restore 后先体检再决定要不要重建」。
- **⚠️「一条库能不能用」要看三个维度，缺一不可**（2026-11-01 查明）：
  **最新日**（够不够新）+ **覆盖只数**（全不全）+ **历史深度**（够不够算）。
  少一个维度就会出现「看起来很新、实际算不出东西」的库 ——
  实测 CI 缓存库最新日是最新的、覆盖也够，但历史只有 54 个交易日，
  而 `pick_history` 的 `build_market_from_db(min_days=221)` 按
  **每只票的 K 线根数**过滤 → 0 只票 → 0 选股 → 导出没有新日期
  → **站点停在 10-29，而行情其实已同步到 10-30**。
  - `scripts/db_freshness.py` 新增 `--min-history-bars`（CI 两个 workflow
    显式传 221）：历史深度不够 ⇒ 判**陈旧谱系**（rc=3）⇒ 冷启动。
  - **增量补缺口不会让历史变长** ⇒ 这类问题只能靠冷启动解开（默认不检查，CI 显式开启）。
  - **⚠️ 冷启动窗口必须 ≥ 450 天，400 天不够（2026-11-05 实测）**：
    实测 `2025-11-05~2026-11-04`（400 天）只拿到 **216 根** < 221 ⇒
    `db_freshness --min-history-bars 221` **永远判它「陈旧谱系」** ⇒
    这条谱系永远当不了谱系根，而且**它不报错**（同步成功、库有数据，
    只是永远不合格）。从 `2025-10-26` 起（374 天）实测 **222 根** ✓。
    ⇒ 三个 workflow 的冷启动窗口都设 450 天（deploy-site / daily-audit /
    gap-heal）。**别再退回 400 天**。
  - **⚠️⚠️ 迁移用了新 SQLite 语法 ⇒ CI 冷启动直接崩（2026-11-05，本轮最难的坑）**：
    `db/migrations/2026_10_24_convertible_bond_constraints.sql` 用了
    `ALTER TABLE ... ALTER COLUMN ... SET NOT NULL`（SQLite >= 3.53）。
    本机 sqlite 3.53.1 正常，但 **GitHub runner 的 python3.11 链接的 SQLite 更老** ⇒
    全新库上 `open_db()` 抛 `sqlite3.OperationalError: near ALTER: syntax error`
    ⇒ 同步 **3 秒**就退出 ⇒ 行情一行没抓 ⇒ 谱系永远建不起来。
    - **为什么本机永远复现不出来**：本地库的 `_applied_migrations` 早记过这个文件，
      **直接跳过** —— 只有「**全新空库**」才会踩到。排查这类问题时，
      **必须用 `rm -f x.db` 之后的全新库复现**，不能拿现有库当证据。
    - 修法：迁移文件可声明 `-- requires-sqlite: 3.53`；`_run_migrations` 解析它，
      版本不够时**跳过并记 warning**（照样记账），而不是让整条流水线崩。
      跳过是安全的：该迁移只为**存量库**补约束，全新库在 base 迁移里就带着约束建表。
    - 测试：`tests/test_migration_sqlite_gate.py`（含「模拟老 SQLite 不崩」）。
    - **推论**：以后任何新迁移若用到较新语法（`ALTER COLUMN` / `DROP COLUMN` /
      `RENAME COLUMN`），**必须**加 `-- requires-sqlite:` 声明，否则 CI 冷启动会静默失败。
    - 排查手段备忘：job 日志要 admin 权限（未认证 403），`artifact` 下载要认证，
      但 **run 页面的 Step Summary 与 annotation 不需要认证**（网页可读）——
      所以「把关键信息写进 `$GITHUB_STEP_SUMMARY` / `::error::`」是唯一可靠的观测通道。
      ⚠️ annotation 只显示**一行**，而 traceback 首行永远是 Traceback (most recent call last):
      ⇒ 必须打**最后几行**（异常类型与消息在末尾）。
  - **release 谱系已在 CI 真正跑通（2026-11-05 04:48 UTC 实证）**：
    `db-lineage` release 上有 `hs300.db.gz`（3.69 MB）+ `lineage-meta.json`，
    meta 为 `max_trade_date=2026-11-04 / codes=300 / min_bars_per_code=222 /
    lineage_ok=true`；下载解压后 `integrity_check=ok`、300 只、88,909 行、222 根。
    这就是「不再依赖 actions/cache」的实证。
    ⚠️ **上面那次是「跑通了但数据停在 11-04」** —— 又踩了两个「步骤 success
    但没做成」的坑，2026-11-05 13:28 的 run `42036072366` 才真正推到 11-05
    （`max_trade_date=2026-11-05 / 89,209 行 / 223 根`，下载解压后 integrity ok）。
    两个坑 + 一个隐性依赖，都值得单独记：

    - **坑 A：瘦身崩了，但 run 依然 success**。
      `slim_db_for_cache.py` 里我把 `deleted_rounds` 只写在 `if latest:` 分支内 ⇒
      CI restore 回来的谱系库 **trade_plan 是空表**（上次瘦身剩 0 行）⇒
      `if latest` 不成立 ⇒ **UnboundLocalError**。workflow 里是：

          if python3 scripts/slim_db_for_cache.py --db hs300.db; then ...
          else echo "::warning::瘦身失败 —— 仍存原库（上传更大但不会丢数据）"

      ⇒ **整个 run 依然 success**，只在 annotation 里留一句「瘦身失败」，
      极容易当成无害告警。**瘦身失败 = 谱系一直不瘦身**，不是小事。
      测试：`tests/test_slim_db_edge_shapes.py`（空 trade_plan / 缺列 都不许崩）。
    - **坑 B：当天永远不算缺口 ⇒ 当天永远补不进谱系**。
      `check_gaps.py` 之前是「**整天**排除当前日历日」（怕收盘前报假缺口，
      这个修复本身是对的，见下一条）。但 gap-heal 在**收盘后**跑（实测 20:34 北京）时，
      当天数据**已经有了**，却仍被排除 ⇒ 11-05 从不被当成缺口 ⇒ 谱系卡在 11-04。
      ⇒ 改成**按时间**判断：北京时间 **15:30** 之后当天就算期望
      （`DATA_READY_HOUR/MINUTE` + `_beijing_now()`）。
      **两头都要对**：收盘前排除（避免假缺口）、收盘后包含（否则当天永远补不进来）。
      测试：`tests/test_check_gaps.py::TestTodayIsTimeAware`（monkeypatch 固定时间）。
      ⚠️ **写这类测试的两个坑（2026-12-07 都踩过）**：
      ① 别用「真实今天 + `day - 1`」当「上一个交易日」—— 周一跑时 `day-1` 是**周日**
      （非交易日）⇒ seed 的数据不被认作前一日 ⇒ 真的上一交易日（周五）被判缺口。
      长假后同理。要用 `market_calendar.trading_days` 算**真**交易日。
      ② 因此用例里的「今天」必须是**固定日期**（该类现用 `_TRADING_DAY = 2026-10-22`），
      不能跟真实日历走 —— `_patch_now` 已把 `_beijing_now()` 整体替换，
      `today` 没有理由跟着变。
      **光固定日期防不住 ①**（周四的 `day-1` 恰是周三，照样绿），
      必须另有显式回归锁 `test_prev_trading_day_skips_weekend` 钉住「周一 → 周五」。
    - **坑 C（隐性）：`TZ` 漏配**。GitHub runner 默认 **UTC**，
      `dt.date.today()` / `bash date +%F` 取的是**系统本地时区** ⇒
      北京 00:00~08:00 跑时「今天」会算成**前一天**。
      `deploy-site.yml` 与 `daily-audit.yml` 早就设了 `TZ: Asia/Shanghai`，
      **`gap-heal.yml` 与 `weekly-evolve.yml` 漏了**（2026-11-05 补上 gap-heal）。
    - **坑 D（最隐蔽）：脚本方式运行时的 import 路径**。
      CI 用 `python3 scripts/xxx.py` 调用 ⇒ `sys.path[0]` 是 **`scripts/`** ⇒
      **仓库根不在导入路径上** ⇒ `from shared_lib.plan_rows import ...` 直接
      `ModuleNotFoundError`。而本机 `.venv` 是 **uv** 建的、**会把项目根塞进
      `sys.path`** ⇒ **pytest 全绿也测不出来**。
      ⇒ 脚本内加 `sys.path.insert(0, str(Path(__file__).resolve().parent.parent))`
      （与 `audit_coverage.py` / `db_freshness.py` / `repair_gaps.py` 一致）。
      测试：`tests/test_scripts_run_as_scripts.py` —— **必须用「干净解释器」**
      （`sys.path` 里没有仓库根，= CI 的情形）以 subprocess 跑脚本；
      用 venv 的 python 测等于没测。
  - **冷启动本身很快**（2026-11-05 实测，全新空库）：
    `sync-hs300-range --gap-fill` 450 天窗口 **41 秒**、80,262 行、300 只。
    腾讯 `newfqkline` 的 `count` 是「从 end_date 往回取 N 根」，
    count=400 一次就能拿到 242 根 ⇒ **不需要多次请求**。
    之前以为「400 天要抓很久」是误判 —— 慢的是 `sync-hs300-meta`
    （300 只逐个拉基本面，本机 ~3.7 分钟）。
  - **⚠️ 共用这份缓存的工作流有四个，改缓存/谱系逻辑时必须四个一起看**：
    | workflow | 何时写 | 谱系根守卫 |
    |---|---|---|
    | `deploy-site` | 交易日 15:30~17:30 北京 | `prices_ok` + 历史深度 |
    | `daily-audit` | 每天 21:00 北京 | 体检/复检干净 + 历史深度 |
    | `gap-heal` | 周日 10:00 北京 | 30 天无缺口 **+ 历史深度**（补抓前不够就扩到 450 天窗口） |
    | `weekly-evolve` | 周五 | 最新日 lag==0 **+ 历史深度** |
    只修其中两个等于没修：漏掉的那个会把短历史库存成**最新**条目，
    而 `restore-keys` 取最新 ⇒ 别的 workflow 下次又捡回短历史库。
    实测（2026-11-01）：gap-heal 跑完存的 artifact 与 10-29 的**逐字节同大小**，
    证明 90 天补抓没增加任何历史长度。
- **数据源能力边界**：**10-29 只存在于东财**（腾讯 qfqday / 新浪都只到 10-28）。
  东财被限流时备源链会静默少一天。审计的 L1 判据是 `>=280 只`，
  280~299 只的「半截天」**不会被拦**。补完要验 `COUNT(DISTINCT code)=300`，
  尤其当日行情。
- **复权口径必须显式记录（2026-10-30）**：东财(`fqt=0`)/新浪是**不复权**，
  腾讯(`fqkline qfq`)是**前复权**。东财不可达时链会退到腾讯 ⇒ **前复权价格被
  静默写进不复权的表**，除权日留下一段假跳空，污染 MA/动量/回测窗口与当天计划。
  - 口径登记在 `data_providers.SOURCE_BASIS`（**唯一真相源**，新增源必须同步登记；
    未登记的源一律当「非首选口径」处理 —— 宁可漏抓也不错写）。
  - `fetch_daily_kline_smart` 返回 `(rows, name, source, basis)`，
    **且必须把 basis 盖到每一行上**（`row.adj_basis = basis`）。
    ⚠️ 只放进返回值是不够的：`PriceRow.adj_basis` 默认 `"none"` ⇒ 不盖的话
    qfq 行会带着 `"none"` 落库 ⇒ **库里说「没混口径」，实际已经混了** ——
    比没有这一列更隐蔽。测试：`tests/test_price_adj_basis.py::TestBasisStampedOnRows`。
  - 落库列 `daily_prices.adj_basis`（migration `2026_10_30_daily_prices_adj_basis.sql`）。
    检测：`db_repository.get_adj_basis_breakdown(conn)`。
  - ⚠️ `akshare_data_provider.fetch_daily_kline_akshare` 用 `adjust="qfq"`
    （**也是前复权**），目前**没有调用方**。哪天接进链路，**必须**显式标
    `adj_basis="qfq"`，否则默认的 `"none"` 会错标。
  - **同口径 ≠ 同字段（2026-11-04 新增 `tencent_bfq` 源）**：东财 `push2his`
    不可达时备源链退到新浪，而新浪 `getKLineData` **只给 OHLC + 成交量**，
    `amount`/`turnover`/`pct_change` 全缺 ⇒ 落库全是 `0.0` ⇒
    「量价齐升」策略的 `pct_change` 判据与回测的成交额口径**静默失效**
    （不报错，算出来全错）。腾讯 `newfqkline` 的 `bfq` 口径与东财 `fqt=0`
    **完全一致**（实测 300 只 × 2 日逐字段对得上）且字段齐全 ⇒ 单列为
    `tencent_bfq`，排在新浪**之前**（同口径下优先选字段全的）。
    ⚠️ **两个腾讯源口径不同，别互相顶替**：`tencent`(fqkline+qfq)=前复权 /
    `tencent_bfq`(newfqkline+bfq)=不复权。
    ⚠️ `tencent_bfq` 的**成交量单位按板块不同**：主板是「手」、科创板 688xxx
    是「股」（688008 给 46199662 = 461997 手）。库里统一存「手」⇒ **688 要 /100**。
    ⚠️ `newfqkline` 的 `count` 是「从 end_date **往回**取 N 根」，不是往后取 ——
    窗口给小了会**静默少一天**。
    ⚠️ 腾讯不给涨跌幅，`pct_change` 由**前收盘价**自算；`field[7]` 是**换手率**
    不是涨跌幅（000001 11-04 换手 0.74% 但跌 0.2549%）—— 搞混则动量选股全错。
    测试：`tests/test_tencent_bfq_source.py`。
  - **腾讯 `newfqkline` 在本机可用（2026-11-04）**：东财 `push2his`（K 线）被墙
    （`RemoteDisconnected`），但 `push2`（实时报价）通 ⇒ 用 `f47`/`f48`/`f168`/`f170`
    可交叉校验落库的 volume/amount/turnover/pct_change。

# 每日巡检与自动补齐（daily-audit.yml）
- 每晚 21:00 北京（13:00 UTC，周一到周五）独立跑一次体检。与 deploy-site 是各自独立的
  workflow，**失败互不影响**（一边红了不拖累另一边），但**共用同一份 hs300.db 谱系**
  （Release `db-lineage` 的 `hs300.db.gz`）——「解耦」指失败隔离，不是数据隔离。
  ⚠️ 写者仍是四个，改谱系逻辑必须四个一起看（见「两谱系分叉」里的那张表）。
- **体检基准**：`market_calendar.trading_days` 算出的真实交易日（近 30 天），
  **完全独立于库内数据**。这是关键 —— 缺口判定若以「库的最后一天」为基准，
  整天漏抓的那天在基准里不可见，永远查不出来（2026-10-26 实际踩过）。
- **三层判定**：L1 行情（该日 < 280 只）、L2 选股（该日无行）、L3 计划（任一应有档位无行）。
- **⚠️ L1 只看行数是有盲区的（2026-12-07 事故）**：「300 行都在」不等于「数据是好的」。那天东财部分不可达 ⇒ 备源链退到腾讯 `qfq` ⇒ **182/300 行变成「有价格、无成交额」的空壳**（amount/pct_change 全 0），其余 118 行是东财 `none` ⇒ 同一天混了两种复权口径。后果：市场宽度被算成「185 家平盘、均幅 −0.23%」，真实是「13 家平盘、均幅 −0.30%」——**均幅被低估 2.5 倍**，而 `check_gaps` 当时报「✅ 无缺口」，数据一路发到线上。
  - 现在 `check_gaps` 多一条判据：`MAX_BASIS_KINDS=1`，**一天里出现两种复权口径就算异常**。
    实测该库 528 个交易日里只有 1 天混口径（2026-11-05），所以误报率极低。
  - **别改成按 `amount` 是否为零判断** —— 历史数据长期缺 amount（281 天全无、219 天部分缺），
    实测会误报 219 天，完全不可用。**basis 混用才是可靠信号**。
  - 混口径**默认只告警、不判红**（既有策略明确「混口径不自动修」，判红会让 gap-heal 永远红）；
    要判红加 `--fail-on-basis-mixed`。修法是「删掉非主流口径的行后用同口径重取」，
    **别直接补抓**（补抓会继续混口径）。
- **⚠️ 凯利样本的「判定完成」判据必须含 `exit_reason`（2026-12-08 事故）**：
  `pick_outcomes` 里曾有 **13,977 行（占凯利样本 70%）** `exit_reason` 为空 ——
  `win`/`outcome_pct` 有值但**没有出场依据**。事故链：旧版标注代码写的行没有
  `exit_reason` 键 ⇒ `outcomes_watermark` 只看 `win IS NOT NULL` 把它们当成水位线
  ⇒ 之后 `evolve` 的 `INSERT OR REPLACE` 只覆盖 `date > 水位线` ⇒ **这批脏行永远
  不会被重跑**（永不自愈）⇒ `fetch_pick_outcomes(judged_only=True)) 同样只看
  `win IS NOT NULL` ⇒ 脏行全部进入凯利统计。
  - **修法（三层，缺一不可）**：`outcomes_watermark` 与 `fetch_pick_outcomes(judged_only)`
    **都**要求 `exit_reason IS NOT NULL`；然后**全库重跑标注**（绕过水位线）。
  - ⚠️ **重跑标注不能走 `evolution.service.run_evolve`** —— 它还会动冠军配置与回滚。
    要只重跑标注就调 `labeling.replay_rows` / `live_rows` 的底层逻辑并自己 upsert。
  - ⚠️ **改了水位线判据后必须全库重跑一次**，否则旧脏行还在库里。
    实测重跑后：20,723 行，judged_only 19,947 → 20,191。
  - ✅ **各策略 p/b/l 几乎不变**（E 变化 ≤ 0.13pp）—— 因为脏行的**判定结果本身是对的**，
    只是没记 `exit_reason`。修的是「可追溯性」与「统计口径」，不是「重算结果」。
    ⚠️ **但按 `exit_reason` 过滤做子集分析会得到严重偏斜的切片**
    （实测「动量突破」在旧数据里过滤后只剩 80 行、E 从 +0.80% 变 −1.63% —— 那是时间切片，不是干净数据）。
  - ⚠️ **修完必须重算当天的选股**：`daily_picks` 也是算在那份坏行情上的
    （实测 11-05 的 57 只选股全部落在空壳行上，0 只有正常行情）。
    修完行情要跑 `pick_history.py --no-sync --date <那天>` 重算，
    否则榜单本身还是错的。
- **L1 缺时只报 L1，派生的 L2/L3 记入 suppressed，避免噪声。**
- **L2/L3 不设行数阈值** —— 选股数量天然波动（55~77 条），设阈值会大量误报。
- **修复边界**：L2/L3 自动补；**L1 分两类，两个窗口**（2026-10-30 改，见下）；
  转债永不自动补（数据源只有实时快照）。
  L2/L3 的「纯计算」只表示**不需要外部数据源**，不是**无副作用**：L3 以
  `paper_trade=True` 执行，会写 `open_positions` / `trade_events`（实测补 10-26 时
  open_positions 该日建仓 1→8、trade_events +7）。
- **⚠️ L1 修复窗口：零行 vs 部分，两个窗口、按交易日算**（2026-10-30 改，改前是
  「所有 L1 缺口统一 7 个**日历日**」，后果见下）：
  - **零行缺口**（当天 0 只 = 那天**从没抓过**，库里根本没有那一段序列，
    **没有序列可污染**）→ 宽窗 `MISSING_DAYS_CAP = 60` 个交易日，自动补抓。
  - **部分缺口**（当天 1~279 只 = 抓了但没抓全，当天**已有**某一口径的行，
    补进来的行可能来自**另一个复权口径**的备源 —— 腾讯 `qfq` 前复权 vs
    东财/新浪 `fqt=0` 不复权，混写会在除权日造出假跳空）→ **按已有行的口径再分**：
    - 已有行**全是不复权**（`Gap.bases == ["none"]`）⇒ 这个半截天是
      **同步被中断**造成的（并发处理 300 只时被打断，前面写进去了后面没写完；
      实测只数单调递减 143→140→137→…→65 正是这个形状）。补齐剩下的票
      **不会混口径** ⇒ 走**宽窗**，自动补齐。
    - 已有行含**前复权**（`qfq`）或**混了两种** ⇒ 补不复权的行会混口径 ⇒
      窄窗 `MAX_PRICE_DAYS = 7` 个交易日，超期只报警。
    - 口径**不可得**（旧报告没有 `bases`）⇒ 保守按上面那条处理。
  - 分类依据是 `Gap.codes`（当天实际只数）与 `Gap.bases`（当天已有行用到的
    口径集合）。**报告里没有这两个字段（旧报告）→ 按部分缺口 + 口径不可得
    处理**（保守：宁可少修，不可混口径）。
  - 窗口按**交易日**算，不是日历日：国庆 8 个日历日只有 5 个交易日，
    日历日窗口在长假后必然错判。日历不可用 → 一律当超窗（只报警）。
  - **为什么必须改**：2026-10-30 巡检报「无法自动修复的缺口」L1 10-14~10-30
    共 13 天。旧实现对所有 L1 缺口统一用 7 天日历窗 → 这 13 天**永久超窗** →
    每晚重复报警、永远不修、run 永远红。而且**只放宽窗口还不够**：10-23~10-30
    那天是**尝试过但补抓失败**（东财不可达；10-29 的数据只有东财有，
    腾讯/新浪只到 10-28）—— 补抓能不能成功取决于数据源，不是窗口。
- **陈旧谱系自愈**（2026-10-30 加）：`daily-audit.yml` 在体检**之前**跑
  `scripts/db_freshness.py`（rc=3 = 落后 > 3 个交易日 = 陈旧谱系）→ 弃库
  (`rm -f hs300.db`) → 450 天冷启动同步 → 再体检。谱系断了太久时在烂谱系上
  打补丁必然被限流打断、缺口又变成「超窗只报警」⇒ 永远红。
  冷启动同步要**放在体检之前**：谱系缺 450 天会报出 450 天的 L1 缺口，
  逐日补抓要几百次请求，必然被限流。
- **通知必须点名正确的产物**（2026-10-30 改）：本地库与 CI 缓存库
  （Actions Cache 里的 hs300.db）是两条独立漂移的谱系。旧的建议
  「手动跑 `bash a-finder.sh fallback`」指向的是**本地库** —— 本地库健康时
  跑它毫无作用，真正坏掉的缓存条目一直坏着。现在按层分开给建议：
  L1 → 重建 **CI 缓存库**（删 Actions 缓存条目 / dispatch deploy-site）；
  L2/L3 → 在 CI 缓存库上跑 `scripts/repair_gaps.py`（纯重算）；
  恒定一行提示检查东财是否限流。
  同理，通知的「原因」要**按类别分组**（`repair_failed` / `missing_lineage` /
  `partial_basis_risk` / `partial_uniform_out_of_window` / `partial_unknown`），
  不能把「尝试过但失败」与「压根没试」混成一句 ——
  混了会把真正在窗内、真正失败的那几天掩盖掉（2026-10-30 实际就掩盖了）。
  `partial_uniform_out_of_window` 是「口径一致但超了自动修复窗」——
  它**没有**混口径风险，人工补抓一下即可，别和真有风险的混在一起说。
- **补计划的真实语义**：不是「只补缺失日期、绝不重算」。`plan build-all --backfill
  --since <最早缺口日>` 会按缺口日**往后重放**所有日期：完整日期命中已有
  `params_hash` 走 `build_plan` 的缓存短路，结果不变；但**部分缺失**的日期会用当前
  `open_positions` 重建，补出的历史计划反映的是重建时的持仓状态，不是当时的快照
  （实测 10-26 重建后 trade_plan 行数与原始不相等）。要原样快照只能靠备份，不能靠重放。
- **L2 缺口必然连带 L3**：选股没有 → 当天计划也无从生成。`repair_gaps.py` 的 L2 动作
  因此同时带 `pick_history` + `plan build` + 一次 `plan build-all --backfill`（日期取
  L2∪L3 并集，命令不重复），否则「补完选股、计划立刻成为缺口」，复检仍 rc=1，要跑
  第二轮才收敛（Task 7 端到端实测）。
- **审计 rc=0 只证明「有数据」，不证明「每只都在」**：L1 判据是 >= 280 只，
  所以部分抓取（280~299）不会被拦，选股会在不完整票池上算 —— 「290 只因为停牌」
  与「290 只因为同步漏了 10 只」用单一阈值无法区分。彻底失败（同步 0 行）会被复检
  抓到。同理「一轮收敛」= 补齐到无缺口，**不是**可逆还原（重建后行数与删除前不等）。
- **修完必须复检**：否则会重演「补了行情但选股没补上却以为修好了」。
- **⚠️「退出码 0」不等于「做成了」（2026-10-31）**：GitHub Actions 里
  **没有 `always()` 的步骤，在上游失败时不会跑**，它的 output 是**空字符串**
  （不是 '0' 也不是 '1'）。判据写成 `== '1'` 时，空字符串被判成「没发生」
  而不是「没跑成」—— 方向正好相反，最危险。
  - 体检/修复/复检三步都带 `always()`；红灯条件必须覆盖
    「audit_rc 为空」「recheck_rc == '2'」「cold_sync_failed」。
    **冷启动彻底失败曾经是绿的 run**（audit_rc 为空 ⇒ 旧条件全假）。
  - `pick_history` 一条榜单都没产出时必须 `raise SystemExit(1)`：
    「无可用行情数据」曾走 early-return、什么都不写却退出 0 ⇒
    修复脚本据此报告「L2 已修复」，复检还是报 L2 缺，
    「一轮收敛」要跑第二轮才成立，中间那轮看起来是绿的、日志里全是 ✓。
- **通知**：三种结局三种措辞 —— ✅ 通过（每日心跳）/ 🛠 已自动修复 / 🚨 需人工。
  心跳是刻意设计的：静默失败最难排查，「今天没收到消息」本身就是信号。
- **手工使用**：
  ```bash
  python3 scripts/audit_coverage.py --db hs300.db            # 体检
  python3 scripts/repair_gaps.py --db hs300.db --dry-run     # 看会修什么
  python3 scripts/repair_gaps.py --db hs300.db               # 真修
  ```
  **非 21:00 时段手工跑，建议显式传 `--today <上一个交易日>`**：体检默认把「今天」
  也算进应有交易日，跨零点后（如 00:06）当天还没开盘，会报
  `[L1] 今天 行情只有 0 只` 这种假缺口。workflow 里已显式传 `--today`，不受影响。

# 行情数据路径（GH 直连，Cloudflare 不存行情）
- **唯一存储**：GitHub Release `db-lineage` 里的 `hs300.db.gz`（2026-11-04 起；
  之前是 `actions/cache`，因双向失效已弃用，见上面「谱系存储」一节）。
  站点只发布它消费的 JSON（picks/plan/portfolio/decide），**原始行情不进 gh-pages**。
- **Worker 只做三件事**（第三件 2026-11-03 加，见「刷新按钮」一节）：
  1. `/api/decide/*`（决策台持仓，D1 仅 `real_positions` / `real_cb_positions` 两张表）
  2. 07:35 / 08:35 UTC 兜底 dispatch cron
  3. `/api/refresh*`（刷新任务队列，D1 仅 `refresh_jobs` 一张状态表）
  **三个职责都不做计算**：行情/选股/计划全在本机 Python 里。
  不要再加第四个职责。
- **不要再把行情写进 D1**：免费版行写入仅 10 万/天，一次 650 天回填 19.5 万行就打爆，
  打爆后的表现是「数据写进去了但游标不推进」，极难排查（2026-10-26 折腾数小时）。
- **已废弃的两条路线**（设计文档留在 `docs/superpowers/specs/`，需要时再查）：
  - Worker 抓取 + D1 存储（2026-10-26）：受 CPU 10ms + D1 行配额双重限制
  - R2 + JSON（2026-10-27）：R2 未开通，用户只用免费额度
- **数据源能力**：东财从 Cloudflare 不可达（实测 520/502），但 **GitHub Actions 可以直连**；
  腾讯 `newfqkline`（`bfq` 不复权）可作为降级源，缺 `amount/turnover`。
- **同步的三个已修缺陷**（别退回去）：
  1. 应有交易日必须来自 `chinese_calendar`，不能只靠「库里已有日期」——否则整天漏抓的
     日子永远补不上（例：10-26 缺、10-27 已入库）
  2. gap-fill 模式不能被 `sync_checkpoints` 短路，否则重试空转
  3. 纯周末缺口段要丢弃（部分数据源对纯非交易日区间返回 501）


# 刷新按钮（本机唯一发布者，2026-11-03）
- 决策台（`/decide`）登录后有「刷新数据」按钮 → Worker `POST /api/refresh`
  → D1 `refresh_jobs` 排队 → 本机 `refresh_agent.py` 轮询领任务 →
  `bash a-finder.sh site --push` → push gh-pages → Cloudflare 同步 Assets → 页面轮询看结果。
- **触发方向是拉模式**：Worker 在边缘够不到本机 `127.0.0.1`，
  由本机轮询 `/api/refresh/next` 领任务（`X-Agent-Secret` 头认证）。
  agent **只做出站请求，不监听任何端口**。
- **gh-pages 的唯一日常写者是本机**：`deploy-site.yml` 已删掉
  `peaceiris/actions-gh-pages` 步骤（CI 仍同步+计算+维护缓存谱系，
  但**不发布**）。`daily-audit.yml` / `gap-heal.yml` 仍保留发布权
  （极低频，只在修复缺口时）。
- **⚠️ 本地 `gh-pages` 分支永远是陈旧的，别拿它判断线上状态**
  （2026-12-10 实测）：`push_site_to_ghpages` 走 `git commit-tree`
  构造 **orphan commit**（无父）再 force-push，**从不更新本地分支**。
  ⇒ 本地 `gh-pages` 停在旧工作流时代的最后一次提交，看起来「落后 15 个提交」，
  **但远端一直是对的**（实测远端 `5fef4c1` = 线上 2026-12-10，逐字节一致）。

  **查线上状态用 `origin/gh-pages`，不是 `gh-pages`：**
  ```bash
  git rev-parse origin/gh-pages        # ✅ 远端（权威）
  git show origin/gh-pages:data/dates.json | head -c 90
  git rev-parse gh-pages                # ❌ 本地（陈旧残留）
  ```

  ⚠️ 本地分支与远端**已分叉**（不是快进关系）⇒ 别用 `git pull` 去「同步」，
  那会试图合并两个无共同祖先的历史。要修引用用：
  `git branch -f gh-pages origin/gh-pages`（纯本地重置引用，不产生提交、
  不影响远端、不动工作树）。
- **两套认证故意分开**：前端端点用登录 cookie（`decide_auth`），
  agent 端点用独立的 `REFRESH_AGENT_SECRET` 头。共用会让一个泄露
  同时丢掉登录态和 agent 通道。
- **发布前有单调性守卫**：`cmd_site` 用 `verify_site_export.py --not-older-than`
  比对线上最新日，比线上旧就**不发布**（2026-10-29 事故的直接教训）。
  线上 HTTP 读不到时兜底读 `origin/gh-pages:data/dates.json`，
  **两个来源都拿不到就 fail closed**（拒绝发布）。
  ⚠️ 兜底**不能**退回 `plan_date` —— 它与产物同源，比较恒真，守卫形同虚设。
- **`cmd_site` 的计划日期对齐 `MAX(daily_prices.trade_date)`**（不是今天）——
  同步失败时按今天生成计划会产出**空计划**。CI 早已这么修，本机这次跟上。
- **过期清理**：`refresh_jobs` 的 pending>10min / running>60min 自动置 `failed`。
  建任务时先清理再用**一条原子 `INSERT ... WHERE NOT EXISTS`** 抢占。
  少了过期清理，agent 崩一次就让刷新永远 409（整个功能报废）。
- **agent 必须带自定义 User-Agent**：Cloudflare 会直接 403 掉 urllib
  默认的 `Python-urllib/3.11`，请求**到不了 Worker**。
  表现是「secret 配对了却一直 403」，极难联想（curl 测同一端点却正常）。
- 运维：`bash a-finder.sh refresh-agent {start|stop|status}`，
  日志 `logs/refresh.log`（流水线）与 `logs/refresh-agent.log`（agent 自身）。
  耗时 15~35 分钟（行情同步 + 历史回补），按钮会轮询显示阶段。
- 部署前必须配好的 secret：`REFRESH_AGENT_SECRET`
  （`wrangler secret put` + 本机 `export` 同值；`deploy-worker.yml` 已接入同步）。
  没配的话 agent 端点一律 401，前端会一直 pending。

# CI 自动部署 Worker（deploy-worker.yml）
- `.github/workflows/deploy-worker.yml`：`worker/**` 或 `wrangler.toml` 推送到 main 时自动部署
  Cloudflare Worker（D1 建表幂等 → 可选同步 DECIDE_* secrets → wrangler deploy → health 自检）。
- 需要 GitHub Secrets：`CLOUDFLARE_API_TOKEN`（Workers Scripts:Edit + D1:Edit）、`CLOUDFLARE_ACCOUNT_ID`。
- `DECIDE_USER/PASSWORD/SECRET` 三个 GitHub Secrets 可选：wrangler deploy 不会删除已有 secrets，
  仅新建或轮换凭据时才配置（且必须三个同时设置，否则报错——防止空值静默覆盖）。
- 本地 `scripts/deploy-worker.sh` 仍可用于首次交互式部署或排障。

# 凯利驱动止损与仓位（2026-12-08 设计 / 2026-12-09 实施）

`kelly_sizing.py` 是**纯函数**模块（无 IO、无 DB 依赖），把 `kelly.py` 的统计量
翻译成「止损宽度 + 仓位 + 决策来源」。`decide_sizing()` 返回 `SizingDecision`。

## 决策表

| 情形 | 判据 | 止损 | 仓位 |
|---|---|---|---|
| 正期望 + 样本足 | `E>0` 且 `n>=150` 且 `implied_stop` 有值 | `implied_stop` | **`R / implied_stop`** |
| 正期望 + 样本不足 | `E>0` 且 `n<150` | `implied_stop` | **0**（只观测） |
| **负期望** | `E<=0` | 兜底（市场状态） | **0** |
| 凯利数据缺失 | 查库失败 | 兜底（市场状态） | 兜底（市场状态） |

- `R` = `config.KELLY_RISK_BUDGET`（0.4% 单笔风险预算）
- 兜底值来自 `risk_manager.get_config(regime, strength)`，**按每只票取**
  （不能统一取 —— 各票的市场状态与信号强度不同）
- **仓位 0 时止损仍照常记录** —— `stop_price` 是观察字段，
  用户与 LLM 叙事都要看到「这个策略如果要做，止损该放哪」

## ⚠️ `f*` 永远不参与仓位（改这块前必读）

`b/l` 只有 2.5%~10.5%，凯利理论仓位会爆炸（RSI超卖实测 **f\*=17.2** = 1720%）。
=> 仓位**恒为 `R / stop_width`**，与 f\* 的量级无关。

**恒等式 `position × stop_width == R` 是验收锁**（实测 5 个 kelly 策略
全部 0.4000%，零例外）。**仓位恒等式一旦被破坏，4 个策略会静默顶到 20% 硬上限**。

⚠️ **实施时踩过的坑（2026-12-09）**：`kelly_sizing.py` 初版写的是
`position = max(p.f_star / 4, 0.0)` —— 是 §4.3「Wilson 收缩实测不可用」
那轮改动的**残骸**（先试 `E_shr/E`、再试 `f*/4`、文档定稿为 `R/stop`，
**代码没跟着改回去**）。它同时违反「f\* 不参与决策」与恒等式两条约定。
=> **改仓位公式前先看 `tests/test_kelly_sizing.py::TestPositionFormula`**。

## Wilson 收缩默认**不参与仓位**

`config.KELLY_SHRINK_WIN_RATE = False`（`shrink_gate` 同样默认关）。
实测两种用法都不可用（干净样本 20191 行）：

1. **当否决门太激进** —— 收缩把 **7 个正期望策略里的 3 个**翻成负期望
   （震荡市精准回踩 E=+0.015% 本就贴着 0、MACD金叉 n=168、多均线突破 n=30）。
2. **当仓位缩放因子不稳定** —— `E_shr/E` 分母趋零 => 系数剧烈跳变
   （实测缩放系数 0.22~0.43，仓位被压到 1.8%~8.3%，且不可复现）。

=> 小样本过度自信改由**样本量门槛**（n<150 => 仓位 0）承担 ——
那条判据更稳健且已在用。`wilson_lower_bound()` 保留备用。

## ⚠️ 变体策略名必须归一化（2026-12-09 实测发现的隐蔽漏洞）

`pick_history.build_top_winrate_picks` 会给策略名加交易次数后缀：
「量价齐升（35次）」「KDJ低位金叉（8次）」—— **不是新策略**。

不归一化的后果**很隐蔽**：变体名在凯利统计里查不到 => 走 fallback =>
**负期望策略的变体绕过了「仓位 0」的禁令**，仍按旧槽位比例建仓。
实测今日榜上 3 个变体名全部走了 fallback。

=> `kelly_sizing.normalize_strategy()` + `_lookup()` 处理；
`plan_builder` 的 override-off 分支也必须用 `_lookup`（直接 `.get()` 会静默 None）。

## 三处用法

| 用途 | 位置 | 行为 |
|---|---|---|
| 止损 + 仓位 | `plan_builder._build_buy_rows()` | 止损与仓位由 `decide_sizing` 决定；`rationale.kelly_sizing_source` 记录来源 |
| 禁仓门禁 | `evolution/allocator.next_config()` | `KellyGate.negative_expectancy` => 负期望策略配额归零（**保留在 active**，可翻身复活） |
| 展示层 | `export_json._export_stats()` | `stats.json`（**`f_star` 不进简报 payload**，见「每日简报」节） |

## ⚠️ 开关与缓存键

- `config.KELLY_STOP_OVERRIDE` **2026-12-09 起为 True** => 止损与仓位同时走凯利口径。
- `params_hash` 只在开关为 True 时并入 `__kelly_stop_override`
  => 缓存键随之切换，**不会命中用旧语义算出的缓存**。
  ⚠️ **止损与仓位必须同一个提交上线** —— 只改止损会让「止损变窄而仓位不变」
  => 单笔风险反而放大。
- 凯利不可用（开关关 / 查库失败）=> 兜底，**行为与凯利上线前完全一致**，
  且**绝不因为凯利不可用而不出计划**。

## 实测影响（2026-12-09，干净样本 20191 行）

| source | 策略数 | 仓位 |
|---|---|---|
| `kelly` | **5** | 4.50%~11.83%（高股息+低波防御 11.83% / 回调买入 8.31% / 震荡市精准回踩 8.33% / 动量突破 4.50% / MACD金叉 7.77%） |
| `negative_expectancy` | **10** | 0 |
| `sample_insufficient` | **2** | 0（RSI超卖 n=85、多均线突破 n=30） |

今日榜（66 只）实测：36 只有凯利仓位、30 只仓位 0、**0 只走 fallback**。

⚠️ **数字会随标注漂移** —— 不要把它写死成不变量，用下面这句复算：
`decide_sizing(kelly_params(fetch_pick_outcomes(conn, judged_only=True)))`。
# 凯利分层统计：策略 × 市场状态（第二期，2026-12-09）

`stratified_kelly.py` 在第一期（按策略分层）之上再按**市场状态**分层。

## ⚠️ 两种 regime 口径**完全不同**，别混

| 口径 | 谁在用 | 怎么算 | 实测分布（530 个交易日） |
|---|---|---|---|
| **横截面**（现行） | `pick_history._detect_market_regime` | 把「每只股票的最后价」当序列喂给 `detect_regime` | bull **6** / sideways 292 / bear **232** |
| **指数时间序列**（本表） | 分层统计 | 真实沪深300 指数的日 K 序列 | bull **201** / sideways 256 / bear **53** |

**横截面口径是坏的** —— `detect_regime` 的语义是时间序列（`prices[-20:]`、
`prices[-1]` vs `prices[-20]`），但调用方传的是**某一天的横截面**
⇒ 算出来是「横截面里的股价离散度」，**与时间趋势无关**。

**独立验证**：用等权均价当指数代理，2024-10 至今真实沪深300 **−6.1%**、
等权均价 **+20.4%** —— 两年是上涨行情，却被判成 232 天 bear。
而现行口径唯一那 6 个「bull 日」（2025-09-01~09-08）恰好是
指数从 60.37 跌到 56.15 的**下跌段**。

⚠️ **别用「标签反了」解释** —— 实测把 bear↔bull 对调后策略表现依然参差，
不是简单互换问题。

⚠️ **别用等权均价代理当指数** —— 实测与真实指数**方向相反**。
库里也没有市值字段（`hs300_metadata` 只有 code/name/industry/region），
本地无法构造市值加权指数。

## 新增组件

| 文件 | 职责 |
|---|---|
| `index_data_provider.py` | 真实沪深300 指数日 K（腾讯 `sh000300`） |
| `regime_series.py` | `detect_regime_series()` —— 指数时间序列口径的逐日 regime |
| `db/migrations/2026_12_10_market_regime_daily.sql` | 市场状态日表 |
| `scripts/sync_market_regime.py` | 同步脚本（实测 **100% 覆盖**库里 530 个交易日） |
| `stratified_kelly.py` | 分层统计 + 带降级的决策 |

## 决策表（带降级）

| (策略, 市场状态) 情形 | 止损 | 仓位 | source |
|---|---|---|---|
| 分层样本足且 E>0 | 分层 `implied_stop` | `R / 分层 implied_stop` | `kelly` |
| 分层样本足但 E<=0 | 兜底 | **0** | `negative_expectancy` |
| 分层样本不足 | **降级到策略层** | 同策略层 | `strategy_fallback` |
| 当天没有市场状态 | 降级到策略层 | 同策略层 | `strategy_fallback` |
| 市场状态表不可用 | 降级到策略层 | 同策略层 | `strategy_fallback` |
| 策略层也不可用 | 兜底 | 兜底 | `fallback` |

⚠️ **降级必须显式可见** —— `source` 会标成 `strategy_fallback`，
理由里写「分层样本不足，降级到策略层」。
**没有这个标注就看不出这单用的是哪层**（第一期与分层看起来都是 `kelly`）。

⚠️ **降级会「掩盖」分层看到的负期望**：
实测动量突破的 bear 层 n=104（<150）、E=−1.372% ⇒ 降级到策略层
⇒ 拿到策略层的 +0.804% ⇒ 仓位 4.50%。
若 bear 层样本够，则会判 `negative_expectancy` ⇒ 仓位 0。
这是决策表的既定语义（样本不足时**不采信**该层的结论），不是 bug。

## ✅ 2026-12-10 起：选股路径也改用真实指数口径（方案 B）

**原先（方案 A）**是「不动选股路径」，只让分层统计用新口径。
**现在**选股也切到 `market_regime_daily`（真实指数）。

`pick_history._detect_market_regime(stocks, conn, trade_date)`：

1. **优先**读 `market_regime_daily`（真实指数口径）；
2. 拿不到（表空 / 该日没有 / 查库失败）⇒ **退回旧横截面口径**；
3. 旧口径的实现**保留**（兜底用，不能删）。

⚠️ **退回时不能硬给 SIDEWAYS** —— 那会让「数据缺失」伪装成
「市场横盘」，是最难查的一类静默错误（信号策略会全部按横盘逻辑走）。
⇒ 有测试锁死（`TestSelectionPathRegime`）。

**影响面（实测）**：两种口径在 327 个可比交易日上**判定全部不同**。
4 个依赖 regime 的策略（KDJ低位金叉 / 布林超卖反弹 / 新高突破 / 箱体突破）
的选股结果会变 —— 实测 KDJ低位金叉的历史选股 75% 落在 bear、
布林超卖反弹 90% 落在 bear。

✅ **凯利的策略层统计不受影响** —— 凯利只看 `outcome_pct` 符号，
与 regime 无关 ⇒ **不需要重新标定凯利样本**。
只有分层口径变了（可用层 16 → 20）。

## 实测（2026-12-09，干净样本 20191 行）

| | 策略层 | 分层 |
|---|---|---|
| 总层数 | 17 | **47** |
| 可用层（n>=150） | 5 | **20** |

**分层带来的实质差异**（同策略跨状态）：

| 策略 | 状态 | n | E | 止损 | 仓位 |
|---|---|---|---|---|---|
| 动量突破 | bull | 884 | **+1.349%** | 10.47% | 3.82% |
| 动量突破 | sideways | 434 | +0.217% | 7.24% | 5.53% |
| 回调买入 | bull | 1068 | +1.061% | 7.20% | 5.55% |
| 回调买入 | bear | 596 | −0.326% | — | **0** |
| 高股息+低波防御 | bull | 2324 | −0.463% | — | **0** |
| 高股息+低波防御 | sideways | 2681 | +0.544% | 4.07% | 9.83% |

⇒ **「熊市不给动量突破仓位」这类能力，策略层做不到**（策略层动量突破
E=+0.804% 恒为正）。

⚠️ **数字会随标注漂移** —— 不要写死成不变量，用下面这句复算：
`stratified_params(rows, fetch_market_regime(conn), KellyConfig())`。

## 无未来函数

`detect_regime_series` 对第 i 天只用 `closes[:i+1]` ——
「站在当天回看」，与历史样本归层一致。
测试 `TestNoFutureLeak::test_regime_for_day_does_not_use_future` 锁死
（变异验证：用未来数据 ⇒ 测试红）。
# 广义凯里公式（2026-12-06）

`kelly.py` 是**纯函数**模块（无 IO、无 DB 依赖，与 `evolution/attribution.py` 同构）：
`kelly_params(rows)` → 每策略的 p/b/l/E/f*，`stability(rows)` → 前后半段 E 同号判定，
`implied_stop(p, b, cfg, l=None)` → 反推止损幅度 `l*`。

## ⚠️ 凯利**不决定仓位金额**（改这块前必读）

用 `hs300.db` 的 16,803 条已判定样本实证检验，结论是**当前边缘水平下不能**：

1. **「只统计止盈止损」是错的** —— time 出场（10 日到期）占 62%（10,450 笔）
   且是**赢家集中地**（胜率 54.2%）。丢弃后 p 从 0.424 塌到 0.232、
   E[每笔] 从 +0.027% 变 **−1.377%**。⇒ **time 出场必须计入**
   （`tests/test_kelly.py::TestKellySampleAccounting` 锁死；已做变异验证）。
2. **标准保守校正会让 f\* 全部崩溃** —— 文献的 Δl=0.01~0.03 针对 10~20% 止损，
   本系统止损仅 4~8%，同样绝对值是 **+49% 相对幅度**。
   ⇒ `config.KELLY_CONSERVATIVE` 默认 **False**。
3. **正期望策略全都不稳定** —— 按 `(date, code)` 排序对半切后，
   **凡是有正期望的策略，没有一个同时满足「稳定」**；唯一同时满足的
   RSI超卖，样本量长期不足 150 门槛。⇒ 凯利只作**观测指标**，不作仓位决策器。

   > ⚠️ **不要在这里写死策略数/正期望数** —— 它们会随 `evolve` 的标注漂移。
   > 实测三个时点：12 策略(GLOBAL E +0.027%) → 15 策略(−0.106%) → 17 策略(−0.106%)，
   > 正期望数 6 → 5 → 7，**但「正期望 ∧ 稳定 ∧ n≥150」始终是 0 个**。
   > 新策略会陆续冒出来且样本极小（实测 `箱体突破` n=12、`新高突破` n=24），
   > 它们被 `enough_samples=False` 挡在配额之外 —— 这是设计行为，不是 bug。
   > 要复算请直接跑 `kelly_params(fetch_pick_outcomes(conn, judged_only=True))`。

> 附注（实施期更正）：规格 v1 的「符号一致率 3/8 / Spearman ρ=−1.095」
> 是在**未排序**的 `rows[:half]` 上算的（SQL 无 ORDER BY），切分点任意。
> 按日期正确排序后结论只会更强，已在规格 §1.2 与附录更正。

## 三处用法

| 用途 | 位置 | 行为 |
|---|---|---|
| 展示层 | `export_json._export_stats()` → `stats.json` | 站点「策略胜率统计」显示 p/b/l/f\*/建议止损/稳定性徽章 |
| 反推止损 | `plan_builder._build_buy_rows()` | `rationale.implied_stop_pct` 参考值；`config.KELLY_STOP_OVERRIDE=True` 才覆盖止损（**默认 False**） |
| 稳定性降权 | `evolution/allocator.next_config()` | 不稳定策略配额权重 ×`KELLY_UNSTABLE_PENALTY`(0.5)；样本不足（n<150）配额归零但**留在 active** |

## ⚠️ 四个易错点

1. **`implied_stop` 的方向**：`f*` 对 `l` **单调递减** ⇒ `l*` 越大表示
   「止损该放更宽」，**不是**「收紧」。等价读法：`l*` 就是
   「单笔亏损 = 仓位 × l\* = 恰好等于风险预算 1%」的宽度。
2. **`implied_stop` 的 None 语义**：只有两种情况返回 None ——
   输入退化（p≤0 或 b≤0）与**负期望**（传了 l 且 `p·b − (1−p)·l ≤ 0`）。
   负期望策略无论止损多宽都不该开仓，故不给「建议止损」。
3. **现有 allocator 已在做 expectancy 硬剔除**（`win_rate < 0.35 or expectancy <= 0`），
   生产中已移除多个策略（KDJ低位金叉等）。凯利**不新增**剔除，只补稳定性维度。
4. **缓存键安全**：`plan_builder` 的 `params_hash` 只在
   `KELLY_STOP_OVERRIDE=True` 时才并入 `__kelly_stop_override`。
   默认不并入 ⇒ 缓存键与改动前一致 ⇒ 不会整库缓存失效、
   也不会因重算长出第二套 `trade_plan` 行（见「trade_plan 会被回补撑大」）。
   **改这里时不要无条件把开关并进哈希。**

## f\* 的哨兵约定

`b == 0`（一次没赢）或 `l == 0`（一次没输）时 f\* 无定义，取 **0.0**。
可交易性请用 `expectancy` 符号与 `implied_stop is None` 判断，
**不要**用 `f_star` 的正负。

## 数据

`pick_outcomes.exit_reason`（`target`/`stop`/`time`）是 2026-12-06 新增列，
由 `labeling.judge()` 写入、`upsert_pick_outcomes()` 持久化（漏传该键会 setdefault None）。
⚠️ 该表由 `db/migrations/2026_08_27_strategy_evolution.sql` 的
`CREATE TABLE IF NOT EXISTS` 建立，**不在 `db_schema.py` 里**；
新列靠迁移 `2026_12_06_pick_outcomes_exit_reason.sql`（字典序在建表之后执行，
所以全新库同样正确）。凯利的**归类只看 `outcome_pct` 符号**，不依赖 `exit_reason`
（该列是审计/扩展用）。历史行该列为 NULL 时一切照常 —— **不影响任何计算**。

**回填的真实情况（2026-12-06 实测）**：`exit_reason` 只对**新写入**的行保证有值。
一次性回填能补上 replay 侧，但**大部分历史 `live` 行为 NULL**（20,487 行里
约 71%），原因：`live_rows()` 是从 `daily_picks` **重算**候选的，而老日期的
`daily_picks` 快照已不在当前序列里 ⇒ 重算不出来 ⇒ 那些行只保留旧的四列。
因为该列不参与计算，**不要**为补齐它去改 `live_rows` 的口径
（那会动到标注语义）；新增行会自动带值。

## Architecture

Entry: `stock_cli.py` → `cli_layer.build_parser/run_cli` (argparse, formatting, Textual UI). Most analysis subcommands take `stocks` (list of `Stock` from `domain_models`) preloaded from local SQLite via `market_data.build_market_from_db` or freshly via `market_data.build_market` (network), then scored through `analysis_service.get_scores`.

Layered modules (top-level flat modules + a few packages):

- **Data ingestion** — `akshare_data_provider.py`, `data_providers.py`, `market_data.py`. Network calls funnel through a single retry layer (network-only, exponential backoff + jitter; HTTP 4xx never retried). `sync_service.sync_hs300*` is the high-level entry; concurrent / rate-limited, with checkpointing table `sync_checkpoints` for resume.
- **Storage** — SQLite only. Schema bootstrap in `db_schema.ensure_schema`; additive changes live in `db/migrations/*.sql` and are applied once-per-file via the `_applied_migrations` table in `db_repository._run_migrations`. Always add new schema via migration files, never by editing `db_schema.py` for an existing DB. Domain row dataclasses (`PriceRow`, `StockMeta`, `FundamentalsRow`, etc.) live at the top of `db_repository.py`.
- **Selection / signals** — `candidate_rules` (形态 candidates), `signal_rules` (detectors), `decision_rules` (primary signal), `scoring` (score_stocks), `stock_strategies` (orchestration). Pluggable per-strategy detectors are in `strategies/` and registered via `strategies/__init__.STRATEGIES` (`箱体突破`, `新高突破`, `布林超卖反弹`, `KDJ低位金叉`, `量价齐升`); multi-factor strategies live alongside (`dividend_multi_factor`, `pharma_multi_factor`, `multi_factor_base`).
- **买入信号榜的策略覆盖（2026-11-12 修）** — `build_buy_picks` 的排序键是
  `(信号个数, -策略优先级, 20日动量)`，于是优先级最低（4）、动量天然为负的
  `RSI超卖` 在候选数 ≥ top 时被 **100% 挤出**（实测 2026-11-12：4 只 RSI(14)<30
  的票在 67 个候选里排 64~67，买入信号榜 0 条 ⇒ 用户报「这个策略没有数据」，
  其实信号是有的）。现在 `_take_ranked_with_strategy_coverage` 保证每个作为
  主策略出现的策略至少 1 个名额，再按原排名补满 top（rank 仍连续）。
  测试：`tests/test_pick_history.py::test_buy_board_keeps_one_slot_per_fired_strategy`。
- **Backtest** — `ma_backtest.py` for the canonical MA-strategy backtest (also exposes `default_candidate_config`). Generic engine lives in `backtest/` (`engine`, `models`, `order_executor`, `cost_calculator`, `performance`).
- **Plan / risk** — `plan_builder.build_plan` builds the daily `trade_plan` rows. Capital tiers and risk constants are in `config.py`: `CAPITAL_TIERS = [50000, 100000, 150000, 200000, 250000, 300000, 350000, 400000, 450000, 500000]` (10 tiers), `DEFAULT_CAPITAL = 100000`, `MAX_POSITIONS = 8`, plus `RR_TARGET`, `MAX_SINGLE`, `MAX_TOTAL`, `SLIPPAGE`, `STOP_ATR_MULT`. `risk_manager.RiskManager` + `market_regime` are re-exported through `shared_lib` so `plan_builder` and `ma_backtest` share one implementation — never re-implement price/sizing logic locally.
- **Strategy evolution** — `evolution/` (`service`, `champion`, `allocator`, `labeling`, `attribution`). Mirrored to schema via `db/migrations/2026_08_27_strategy_evolution.sql`.
- **可转债** — 转债数据源只有**实时快照**（`ak.bond_zh_cov()` 无历史日接口），
  所以转债榜单**只能有"当天"这一份**；用 `--date` 指定历史日期会被拒绝
  （`cb_pipeline.build_cb_picks` 返回 warning），因为把今天的快照挂到别的日期下
  是错标数据，比缺失更糟。榜单日期取「库里最后一个交易日」而不是 `today()`
  （否则周末跑会写出 2026-10-25 这种不存在的交易日）。
- **`a-finder.sh site` 现在也会同步转债（2026-11-12 加）**：导出前跑
  `stock_cli.py cb-picks --top "$top" --concurrency 2 --rate 4 --date "$plan_date"`，
  失败只告警、不中止导出/发布；`--no-cb` 可跳过。dsh 插件 `dsh-a-finder-sync` 的
  一键同步与 `a_finder_sync` 工具因此默认带转债 —— 插件**只透传 `--no-cb`**，
  不重写流水线（否则会出现第二个真相源）。
  ⚠️ `--date "$plan_date"` 是**防错标守卫**，不是冗余参数：`cb_pipeline` 只接受
  == 今天的日期，所以行情同步失败、库最新日落后时会拒绝把今天的实时快照写进
  旧日期；非交易日同样拒绝（CLI exit 0，流水线继续）。别为了让转债在周末也更新
  而删掉它。测试：`tests/test_site_cb_sync.py`（bash 桩跑 `cmd_site`）+
  `tests/test_plugin_cb_sync.py`（node 跑插件）。
- **可转债** — `cb_data_provider.py`（akshare 多源降级）、`cb_repository.py`（`cb_` 表读写，写入用 SAVEPOINT 原子化）、`cb_pipeline.py`（编排）、`strategies/convertible.py`（粗筛/打分/预警）。表前缀 `cb_`，与股票体系完全隔离；转债整手 10 张（面值 100 元），风控独立于 `risk_manager.py`（`config.CB_RISK`：止损-8% / 止盈+20% / 单只15% / 10张一手）。分组打分：债底40%/股性30%/条款30%，缺失因子组内重新归一化。数据源：`bond_zh_cov`（全市场）→ `bond_zh_cov_info`（裸 6 位代码）→ `bond_cb_redeem_jsl`（强赎状态）。
- **日期筛选组件** — `templates/components/date_filter.html`（Jinja macro）+ `static/css/date-filter.css` + `static/js/date-filter.js`。五个页面统一用它：picks/plan 用完整版（`date_filter('d','日期')`），cb/decide/portfolio 用 `compact=true`。portfolio 的日期来源是 `/api/portfolio/dates`（只列档位组合真有 `trade_plan` 行的日期；必须排除 `default` 档，否则选中后「当日计划」恒为空）。组合 PnL 支持 `as_of`：`/api/portfolio/summary|detail?date=YYYY-MM-DD` 会按该日重建（`db_repository.rebuild_positions_as_of` 用 trade_events 做移动平均成本还原持仓，价格取该日或更早最近收盘）；不传 date 仍是原「当前状态」计算。能力：‹/› 步进交易日（选项按新→旧排列，方向在 JS 里换算）、`?d=YYYY-MM-DD` URL 状态（停留在最新时不写入参数）、键盘 ←/→/Home/End、加载/错误/成功三态类（`setDateFilterState`）。八态预览见 `docs/previews/date-filter.html`。新增页面用该组件时不要自建日期控件，否则又会出现多套日期交互。
- **Views** — `view_models` builds row tuples from `Stock`/`scores`; `formatter.format_table/format_lines` renders CLI tables. `pick_history.run_picks` (with `do_sync=False` flag) is what the web "重算榜单" button calls.
- **涨跌% / 收益% 两列语义（2026-11-12 修）** — `daily_picks.buy` 就是榜单日的收盘价
  （`pick_history` 取 `prices[-1]`），所以「自买入收益」在**榜单当天恒为 0** ——
  默认视图（最新榜单）整列 0.00% 曾被用户当成数据坏了。现在两列分开：`day_pct`
  = 榜单交易日当天涨跌幅（默认榜单也有真实数字），`ret_pct` = 自买入收益
  （榜单日 == 最新行情日时返回 None，页面显示「—」）。`day_pct` 优先用落库的
  `pct_change`，但**整天全 0 视为备源缺字段**（2026-11-05 实测 300 只全 0，
  收盘价其实有涨有跌），改用「收盘/前收盘」自算。`app.py` 的 `/api/picks` 与
  `export_json.py` 是两条读路径，规则必须同步（测试：`tests/test_web_picks_pct.py`）。
- **Web** — `app.py` (Flask, ~350 lines) serves Jinja2 templates from `templates/` and static assets from `static/`. Pages: picks (`/`), cb (`/cb`)。**（2026-11-05 起 `plan` / `portfolio` / `decide` 三个页面已下线，见下节）** JS is Vanilla ES6 modules in `static/js/` (no jQuery). Bootstrap 5.3.3 and Chart.js 4.4.1 are vendored locally in `static/vendor/` (no CDN dependency). Dual deployment: Flask API mode and static JSON+HTML mode (gh-pages via `export_json.py`). Static asset URLs carry `?v=<git-sha>` cache-busting (Cloudflare serves `static/*.js` with `max-age=14400`).
- ~~**10w 决策台**~~ — **已于 2026-11-05 下线**（见「已下线功能」一节）。以下是当时的设计记录，仅供恢复时参考：`/decide` 按 `config.PORTFOLIO_10W`（8w 股 + 2w 债、≤8 只、单票 ≤10%、总仓位 ≤75%）展示今日执行清单，对照用户手工录入的真实持仓（`real_positions` / `real_cb_positions`，仓储 `real_position_repository.py`）高亮偏差。判定逻辑在 `decide_service.py`（纯函数，10 类偏差 × info/warn/danger）。**读取 `trade_plan` 的 10W 档位必须按 code 去重**——回补会用不同 `params_hash` 追加重复行。
  ⚠️ **这条以前只做到一半（2026-11-05 修）**：去重键写的是 `(code, action)`，
  而 `buy` 与 `hold` 是**不同的 action** ⇒ 同一只票既能 `buy` 又能 `hold` 时两个键都不同
  ⇒ **都能通过去重 ⇒ 组合页上同一只票渲染两行**（实测线上 5W 重复 3 只、50W 重复 4 只）。
  现在统一走 `shared_lib/plan_rows.dedupe_plan_rows`：**每个 code 只留一行**，
  多行时按 `ACTION_PRIORITY = {buy:0, hold:1, exit:2}` 保留更可执行的那条。
  `export_json.py` 与 `app.py` **各有一份读路径** ⇒ 规则必须共用这个模块，否则两份必然漂移。报告见 `docs/reports/10w-decision-system.md`。
- **持仓云端化（Worker + D1）** — ⚠️ **2026-11-05：决策台下线后，这条链路只剩 Worker 侧的 API 在跑，站点已无页面使用它**（`/api/refresh` 刷新队列仍在用）。恢复决策台时再按下面的记录接回来。持仓的唯一真相源是 **Cloudflare D1**，由 `worker/index.js` 提供 `/api/decide/*`（读公开、写需登录的 HttpOnly Cookie）。**登录是双因子**：`DECIDE_USER` + `DECIDE_PASSWORD`，签名密钥 `DECIDE_SECRET`，三者都走 `wrangler secret put`；前端用 Bootstrap Modal（`templates/components/decide_login_modal.html`），不使用浏览器原生弹窗。本地 SQLite 同名表保留但不再写入。**对比逻辑有 Python 与 JS 两份实现**：`decide_service.py`（服务端/导出）与 `static/js/decide_compare.js`（前端实时算），由 `tests/test_decide_compare_parity.py` 用 node 跑同一 fixture 保证逐项一致；配置来源 `data/decide-config.json`。D1 建表见 `worker/schema.sql`，部署见 `wrangler.toml`（路由 `ycu.space/api/*`）与 `scripts/deploy-worker.sh`。
- **Shared plan/backtest** — `shared_lib/strategy.py` exposes `PlanRow`, `params_hash`, `compute_plan_prices` and re-exports `RiskManager`, `PositionConfig`, `default_candidate_config`. Treat it as the single source of truth — both `plan_builder` and `ma_backtest` import from here.

## Conventions

- Configurable defaults only via `config.py` (capital tiers, risk constants, sync sleep). New tier values require updating `config.CAPITAL_TIERS` and the CLI validator.
- SQLite is the only DB; no ORM. Repository code in `db_repository.py` is the only place that issues raw SQL for domain tables — CLI/UI layers go through it.
- Logs land in `logs/fetch_success.log` and `logs/fetch_failed.log` during sync; web log is `web.log`; daemonized CLI log is `a-finder.log` (via `a-finder.sh daemon`).
- New strategies: drop a detector in `strategies/`, register in `strategies/__init__.STRATEGIES`. For factor strategies, extend `multi_factor_base.py`.
- New schema columns: add a `db/migrations/<YYYY_MM_DD>_<name>.sql` file; do not edit `db_schema.py` for already-deployed DBs.
- **改 workflow 的 `run:` 块后必须验 YAML**：`run: |` 是块标量，
  **缩进 0 的行会直接截断它** ⇒ 整个 workflow 文件变非法 YAML、根本加载不了。
  内联 Python 用**单行** `python3 -c "..."`，或 heredoc 但每行都缩进到与
  run 块同级（YAML 会统一剥掉公共缩进）。校验：
  `python3 -c "import yaml;yaml.safe_load(open('.github/workflows/x.yml'))"`
  + 把每个 `run:` 块喂给 `bash -n`。（2026-11-01 实际踩过，已修回。）
- **新增 Cloudflare 资源前先核对免费额度与 token 权限**：给 `wrangler.toml` 加资源绑定
  （R2 / routes / 新 D1 表）需要 token 具备对应权限，否则 `wrangler deploy` 直接失败，
  而 CI 只显示一条报错（2026-10-26 因 `routes` 缺 Zone 权限，部署连续失败数小时）。

## Notes for Future Sessions

- Persistent memory is mandatory (see top-level project instructions). Before non-trivial work, `icm recall "<query>" -t context-a-finder-cli`; after architecture/decision/error/taste events, `icm store` immediately under the matching topic.
- Bash output should go through `rtk` (see top-level RTK rules); e.g. `rtk git status`, `rtk pytest tests/`.
- Known resolved errors live in `.learnings/ERRORS.md` (sync transient failures, `bash nounset` array expansion, `ruff` not installed, console-script missing). Check there before fixing seemingly novel failures — the fix pattern is usually already documented.
- The Chinese design doc at `system-design.md` is aspirational product/market context, not implementation spec.

# 策略研究页（2026-12-23，第一期）

站点新增 `/research` 页：策略状态机、门槛+评分、5 类胜率、滚动样本外与分层。

## 架构：research/ 纯函数内核 + 单一 JSON

- `research/` 里**除 loader.py 外全部无 IO、无 Flask 依赖** ⇒ 单测不需要数据库。
- `scripts/generate_research.py` 产出**唯一**的 `site/data/research.json`；
  Flask `/research` 与静态站 `/research.html` **读同一份** ⇒ 不会漂移。
  （反例：`app.py:356` 的 `/api/stats` 缺 kelly 字段，而 `export_json.py` 有
  ⇒ 本地站与线上站显示不同。本设计从架构上消除这类问题。）
- 研究快照是**策略级**产物（不是日更）：带 `as_of_date`（评估基准日）与
  `data_through`（行情最新日）两个日期。

## ⚠️ 四条红线

1. **「超额」一律用真实沪深300（`sh000300`）**。
   `ma_backtest.py` 原来用「全部 aligned_stocks 等权均值」当基准，实测与真实指数**方向相反**
   （真实 -6.1% vs 等权 +20.4%）⇒ 所有超额结论都不可信。已换成 `index_prices` 表。
2. **算不出来就 `null` + 原因**，禁止用 `0` 冒充（`0` 只表示「真的是 0」）。
3. **门槛只有 `FAIL` 排除出排名**。PARTIAL / UNAVAILABLE 仍进排名但显式标注。
   （曾误写成「只有 PASS 才进排名」⇒ 门槛 3/5 对所有策略 PARTIAL、
   门槛 1 对基本面策略 PARTIAL ⇒ 整页一条都排不出来。）
4. **覆盖度只反映「数据不可得」，不反映「数据被污染」**。
   覆盖度上限 = 0.30 + 0.25×(2/3) + 0.20 + 0.15×0 + 0.10×(2/3) = **0.7333**
   （概率校准整维度不可得；稳定性缺行业、换手成本容量缺容量）。

## 样本外切分

- 切分点 **2026-09-08**：`strategies/`、`candidate_rules.py`、`signal_rules.py`、
  `market_data.py` 自那天起**零改动**（`git log` 实测）。
- 开发期 2025-08-28 ~ 2026-08-24（**末 10 个交易日已 purge** ——
  它们的 10 日持有窗口与准封存期重叠，会标签泄漏）；
  准封存期 2026-09-08 ~ **2026-11-23**。
- ⚠️ `as_of_date = 2026-11-23`（最后一个**有已判定样本**的日期），
  **不是** `pick_outcomes.MAX(date)` = 2026-12-07 —— 那天的样本 `win=NULL`
  （`MAX_HOLD=10` 要等未来 10 根 K 线）。
- 两条 caveat 必须在页面上：① 期间配额被进化机制调整（`strategy_config` v1→v2）
  ⇒ 策略级信号评估干净、**榜单级不干净**；
  ② 基本面策略在准封存期仍用 2026-10-25 快照 ⇒ 样本外结论**降级标注**。

## 关键文件

- `research/{registry,loader,oos,metrics,gates,scoring,states,thresholds}.py` — 内核
- `scripts/generate_research.py` — 产出 research.json + `research_snapshots`
- `scripts/sync_index_prices.py` — 指数落库
- `static/js/research.js` + `templates/research.html` + `static/css/research.css` — 页面
- `tests/test_research_*.py` — 12 个测试文件

## 已知不可得（一期不做，第二期前置）

| 项 | 缺什么 |
|---|---|
| 概率校准（上游 §8） | 无预测模型 |
| 行业分层 | 行业分类 0/331 |
| 容量近似 | 无市值字段 |
| 基本面时点验证 | `fundamentals` 无 `available_at`（单日快照） |

> 换手率 / 交易成本**不是**不可得：`scripts/generate_research.py::_turnover_cost`
> 用 `ctx.portfolios`（`daily_picks` 逐日持仓）差分算出「按调仓日平均」，
> 已进评分（换手、成本子项）。

## 状态徽章颜色

`tokens.css` 的 `--color-state-*` **独立于涨跌色** ——
`--color-up` 绑在 `--color-bad`（红）上，状态色不能复用。

## 一期遗留 / follow-up

以下为 review 记录，**已决定不在本期修**：

- **`strategy_registry` / `strategy_state_transitions` 两张表建了但从未写入**（一期只写 `research_snapshots`）—— 状态每次由 `derive_state` 重算写进 JSON；要落库需在 `generate()` 里补写。
- **daily-audit 的 briefing 归档风险**：`daily-audit.yml` 的 export 从 fresh checkout 出发（`data/briefing-input*.json` 被 gitignore），export 会删 `briefing.html` ⇒ 该 workflow 发布时可能丢掉整份简报数据（研究页的步骤本轮已补进 daily-audit）。
- **`ma_backtest.py` 股票端仍按位置截断**（不是按日期）⇒ 298 只里只有约 1/3 的日期向量与全局交易日网格逐位一致（基准一侧已按日期对齐）；股票端日期对齐是更深的既有缺陷。
- `ma_backtest.py` `benchmark_missing_days>0` 时 excess 是「全窗口策略 vs 有效日基准」的不同期间比较。
- **Task 16 as-of**：`pick_outcomes.date <= as_of` 按 pick 日期截断，未按 `exit_date`（约 602 条 look-ahead）→ 该口径的注释要写明语义。
- 门槛 `MIN_GATE_SAMPLES=100` 不足 ⇒ gate2/gate3 UNAVAILABLE → eligible 仍可能 True（「只有 FAIL 排除」的直接结果，需产品决定是否给「样本不足不可排名」加一档）。
- gate3 `worst_year_excess` 用的 samples 含 `out`（embargo 带）样本（约 632）—— 与 docstring「dev+holdout」不完全一致，影响 ~1e-3、不改 gate 结果。
- 「超额」两个口径：`oos.holdout.excess`（样本级，只对有样本日） vs `risk.annual_excess`（cohort 级含空仓期）—— 可能符号相反，页面需说明。
- 设计 spec §10.2/§10.5 未实现项：可排序列、13 项风险指标全渲染（worst_year/cumulative 缺）、dev/holdout 对比条、样本数卡片、移动端 card 渲染、skeleton 加载态。
- `dataset_version` 只看 shape（最新日+只数+行数+混口径天数）不看内容；空表语义不一致；`strategy_version` 恒为 "1.0.0"；`universe_version` 的来源（hs300_constituents）与 `build_market_from_db` 优先用 hs300_metadata 可能有差。
- `recovery_days` 用哨兵（未恢复 = len(series)）进入评分（输出 `drawdown_recovery_days: null` + `recovery_status: "未恢复"`）；`annual_vol` 已算，`worst_year`/累计收益仍缺。
- 状态机：`SUSPENDED` 语义比设计宽（任何 data_anomaly 即 SUSPENDED）；`promotion_win_rate` 用的是 dev 期胜率（启发式）；`_PRIORITY` 是死代码。
- 门槛 `data_quality_ok` 已由 holdout 窗口推导；`anomaly` 仍恒 False（无自动判定）。
- 灯色对比度：state badge 已过 AA；`gate-mark` / `strategy-card__caveat` 的 light 前景色仍可能不到 4.5:1（pre-existing，未修）。
