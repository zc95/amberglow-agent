import { expect, test, vi } from 'vitest'
import { choicesFor, drawBatch, firstBatch } from './exampleBatches'

const topics = ['weather', 'technique', 'editing', 'equipment', 'location', 'workflow', 'critique']
// 构造刚好能分成七批的题库，验证一轮内既无重复也无遗漏。
const pool = topics.flatMap((topic) => [1, 2, 3].map((n) => ({ topic, label: topic, text: topic + n })))

test('首批按配置顺序固定，后续六批随机且不重复', () => {
  const { batch, remaining } = firstBatch(pool)
  expect(batch).toEqual(pool.slice(0, 3))
  const seen = new Set(batch)
  let rest = remaining
  while (rest.length) {
    const next = drawBatch(rest)
    expect(new Set(next.batch.map((item) => item.topic)).size).toBe(3)
    for (const item of next.batch) {
      expect(seen.has(item)).toBe(false)
      seen.add(item)
    }
    rest = next.remaining
  }
  expect(seen.size).toBe(pool.length)
})

test('首批不受随机数影响，第二批开始随机抽取', () => {
  const random = vi.spyOn(Math, 'random')
  try {
    random.mockReturnValue(0)
    const a = firstBatch(pool)
    const second = drawBatch(a.remaining)
    random.mockReturnValue(0.99)
    const b = firstBatch(pool)
    expect(b.batch).toEqual(a.batch)
    expect(drawBatch(b.remaining).batch).not.toEqual(second.batch)
  } finally {
    random.mockRestore()
  }
})

test('按问题文案去重，末批不足三条时不提前重复', () => {
  const examples = pool.slice(0, 5).map(({ topic, label, text }) => ({ topic, label, question: text }))
  const rows = [...examples, examples[1]]
  const choices = choicesFor(rows)
  expect(choices).toHaveLength(5)
  const { remaining } = firstBatch(choices)
  const last = drawBatch(remaining)
  expect(last.batch).toHaveLength(2)
  expect(last.remaining).toEqual([])
  expect(drawBatch([]).batch).toEqual([])
})
