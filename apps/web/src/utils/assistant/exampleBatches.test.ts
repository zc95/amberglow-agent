import { expect, test } from 'vitest'
import { batchesFor } from './exampleBatches'

const examples = Array.from({ length: 7 }, (_, i) => ({
  topic: 'weather',
  label: '气象',
  question: '问题' + i,
}))

test('多次加载都按配置顺序分页，最后一页不补齐', () => {
  const expected = [examples.slice(0, 3), examples.slice(3, 6), examples.slice(6)]
  expect(batchesFor(examples)).toEqual(expected)
  expect(batchesFor([...examples])).toEqual(expected)
})

test('分页前去除空白和重复项，保留最先出现的题目与分类', () => {
  const duplicate = { ...examples[0], label: '重复', question: ' 问题0 ' }
  const blank = { ...examples[1], question: '  ' }
  expect(batchesFor([blank, examples[0], duplicate, ...examples.slice(1, 3)])).toEqual([
    examples.slice(0, 3),
  ])
  expect(batchesFor([blank])).toEqual([])
  expect(batchesFor([])).toEqual([])
})
