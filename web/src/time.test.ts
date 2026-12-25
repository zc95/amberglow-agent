import { test, expect } from 'vitest'
import { dateCN } from './time'
test('按北京时间跨日', () => {
  expect(dateCN(Date.parse('2026-12-24T16:01Z'))).toBe('2026-12-25')
})
