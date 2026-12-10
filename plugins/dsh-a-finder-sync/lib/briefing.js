// Briefing generation: build prompt, validate output, deliver via Schedule.
//
// After performSync completes, index.js checks data/briefing-input.json.
// If it exists and is_trading_day == true and date matches DB latest,
// this module delivers a one-shot prompt to the DSH session so the agent
// can generate LLM narrative and write site/data/briefing-YYYY-MM-DD.json.

import { readFile } from 'node:fs/promises'
import { join } from 'node:path'

/**
 * Decide whether to generate a briefing for this sync run.
 * @param {object} input - Parsed briefing-input.json
 * @param {string} dbLatest - Newest trade_date from the database
 * @returns {boolean}
 */
export function shouldGenerateBriefing(input, dbLatest) {
  if (!input || typeof input !== 'object') return false
  if (input.is_trading_day !== true) return false
  if (!input.date) return false
  if (dbLatest && input.date !== dbLatest) return false
  return true
}

/**
 * Build the prompt delivered to the agent session.
 * @param {object} input - Parsed briefing-input.json
 * @param {string} projectDir - Repository root
 * @returns {string}
 */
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
    '   可用 strategy_mix 里的 expectancy_pct / stable / enough_samples /',
    '   implied_stop_pct 描述「证据质量」（如「动量突破期望最高，但前后半段不稳定」）。',
    '   enough_samples 为 false 的策略必须说明「样本量不足」，不许只夸期望高。',
    '   ⚠️ 禁止把期望或建议止损换算成仓位建议（如「建议加到 X% 仓位」）——',
    '   期望是每笔平均收益的统计量，不是仓位。',
    '   ⚠️ 禁止编造 f* 或任何未在数据里给出的凯利数值。',
    '   可用 market_regime.layers 看**同一策略在不同市场状态下的表现**（bull/sideways/bear），',
    '   例如「动量突破在牛市的期望为正、在熊市为负」。',
    '   ⚠️ 只能用 layers 里给出的数值，禁止推算未给出的状态。',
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

/**
 * Validate the agent's output before writing.
 * @param {object} output - Parsed JSON from agent
 * @param {string} expectedDate - The date we asked for
 * @returns {boolean}
 */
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

/**
 * Read briefing-input.json and deliver a one-shot task if conditions met.
 * @param {object} options
 * @param {object} options.service - DSH Schedule service
 * @param {string} options.projectDir - Repository root
 * @param {string} options.dbLatest - Newest trade_date from DB
 * @returns {Promise<{action: string, detail?: string}>}
 */
export async function deliverBriefingTask({ service, projectDir, dbLatest }) {
  const inputPath = join(projectDir, 'data', 'briefing-input.json')
  let input
  try {
    const raw = await readFile(inputPath, 'utf8')
    input = JSON.parse(raw)
  } catch {
    return { action: 'skipped', detail: 'briefing-input.json 不存在或不可读' }
  }

  if (!shouldGenerateBriefing(input, dbLatest)) {
    return { action: 'skipped', detail: '非交易日或日期不匹配' }
  }

  const prompt = buildBriefingPrompt(input, projectDir)
  const title = 'a-finder 简报生成 ' + input.date

  try {
    await service.create({
      title,
      prompt,
      timing: { kind: 'at', at: new Date().toISOString() },
      target: { kind: 'new_once' },
    })
    return { action: 'delivered', detail: '已投递简报生成任务 ' + input.date }
  } catch (error) {
    return { action: 'failed', detail: String(error) }
  }
}
