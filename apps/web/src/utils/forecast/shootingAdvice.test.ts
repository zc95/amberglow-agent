import { expect, test } from 'vitest'
import { fog, lowCloudGap, lowCloudLimit, visibilityMetric } from './shootingAdvice'
const GFS = { low: 10, mid: 30, high: 15, wind: null }
// 两套低云量相差恰好 15 个百分点，便于验证超过阈值与等于阈值的区别。
const models = { GFS, ECMWF: { ...GFS, low: 25 } }
test.each([
  [null, '—', '', '资料不足'],
  [0, '0', 'm', '远景受限'],
  [900, '900', 'm', '远景受限'],
  [1000, '1.0', 'km', '远景受限'],
  [5000, '5.0', 'km', '远景偏朦胧'],
  [10000, '10.0', 'km', '视程较好'],
] as const)('能见度 %s 的单位和拍摄提示', (m, value, unit, hint) => {
  expect(visibilityMetric(m)).toEqual({ value, unit, hint })
})
test('区分有雾、无雾和暂无数据', () => {
  const surface = { visibility_m: null, precipitation_probability: null, pm2_5: null }
  expect(fog({ surface: { ...surface, fog: true } })).toBe('有雾')
  expect(fog({ surface: { ...surface, fog: false } })).toBe('无雾')
  expect(fog({ surface: { ...surface, fog: null } })).toBe('—')
})
test('低云量差异以百分点计算，缺测时不比较', () => {
  expect(lowCloudGap({ models })).toBe(lowCloudLimit)
  expect(lowCloudGap({ models: { GFS, ECMWF: { ...GFS, low: 26 } } })).toBeGreaterThan(lowCloudLimit)
  expect(lowCloudGap({ models: { GFS, ECMWF: { ...GFS, low: null } } })).toBeNull()
})
