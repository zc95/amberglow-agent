import type { QuestionExample } from '../../api'

export const batchSize = 3
export type Choice = { topic: string; label: string; text: string }

/**
 * 清理空题目并按显示文本去重。
 * @param examples 已替换城市和早晚占位符的问题列表
 */
export function choicesFor(examples: QuestionExample[]): Choice[] {
  const seen = new Set<string>()
  return examples.flatMap(({ topic, label, question }) => {
    const text = question.trim()
    if (!text || seen.has(text)) return []
    seen.add(text)
    return [{ topic, label, text }]
  })
}

// 首批按配置顺序展示，后续才随机抽取，确保首次进入时的示例组合稳定。
/**
 * 切分首屏示例与本轮剩余题目。
 * @param pool 按配置顺序排列的完整题库
 */
export function firstBatch(pool: Choice[]) {
  return { batch: pool.slice(0, batchSize), remaining: pool.slice(batchSize) }
}

// 每轮只从剩余题目里抽取。最后一批不足三条时不提前借用下一轮。
/**
 * 按主题分散抽题，返回本批和剩余题目。
 * @param pool 本轮尚未展示的题目，抽取前先复制
 */
export function drawBatch(pool: Choice[]) {
  const remaining = [...pool]
  const batch: Choice[] = []

  while (remaining.length && batch.length < batchSize) {
    const unused = remaining.filter((item) => !batch.some((p) => p.topic === item.topic))
    const options = unused.length ? unused : remaining
    // 优先消耗剩余题目多的主题，避免最后几批都挤在同一类。
    const counts = new Map<string, number>()
    for (const { topic } of options) counts.set(topic, (counts.get(topic) ?? 0) + 1)
    const largest = Math.max(...counts.values())
    const tied = options.filter((item) => counts.get(item.topic) === largest)
    const chosen = tied[Math.floor(Math.random() * tied.length)]
    batch.push(...remaining.splice(remaining.indexOf(chosen), 1))
  }
  return { batch, remaining }
}
