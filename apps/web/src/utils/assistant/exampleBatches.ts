import type { QuestionExample } from '../../api'

const batchSize = 3

// 保留配置顺序，忽略空题与重复题，最后一页不足三条也不重复展示。
export function batchesFor(examples: QuestionExample[]) {
  const seen = new Set<string>()
  const batches: QuestionExample[][] = []
  for (const example of examples) {
    const question = example.question.trim()
    if (!question || seen.has(question)) continue
    if (seen.size % batchSize === 0) batches.push([])
    seen.add(question)
    batches[batches.length - 1].push({ ...example, question })
  }
  return batches
}
