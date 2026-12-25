import type { QuestionExample } from './api'

export const batchSize = 3
export type Choice = { topic: string; label: string; text: string }

export function choicesFor(examples: QuestionExample[]): Choice[] {
  const seen = new Set<string>()
  return examples.flatMap(({ topic, label, question }) => {
    const text = question.trim()
    if (!text || seen.has(text)) return []
    seen.add(text)
    return [{ topic, label, text }]
  })
}

export function firstBatch(pool: Choice[]) {
  return { batch: pool.slice(0, batchSize), remaining: pool.slice(batchSize) }
}

// 每轮只从剩余题目里抽取。最后一批不足三条时不提前借用下一轮。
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
