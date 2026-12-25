import { expect, test } from 'vitest'
import { fog, shootingAdvice, visibilityMetric } from './shootingAdvice'
const GFS = { low: 10, mid: 30, high: 15, wind: null }
// 两套低云量相差恰好 15 个百分点，便于验证超过阈值与等于阈值的区别。
const models = { GFS, ECMWF: { ...GFS, low: 25 } }
test.each([
  ['较有利', '值得期待'],
  ['一般', '可以关注'],
  ['较不利', '条件不佳'],
])('评级 %s 显示为 %s', (level, text) => {
  expect(shootingAdvice({ level, models })).toBe(text)
})
test('拍摄建议采用服务端综合判断，优先于旧版云层评级', () => {
  const shooting = { label: '谨慎出发', conditions: '预计有雾。', summary: '预计有雾，远景可能受限。' }
  expect(shootingAdvice({ level: '较有利', models, shooting })).toBe('谨慎出发')
})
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
test('暂无数据和低云预报分歧分别提示', () => {
  const ECMWF = { ...GFS, low: 26 }
  const level = '待确认'
  expect(shootingAdvice({ level, models: { GFS, ECMWF } })).toBe('预报分歧')
  expect(shootingAdvice({ level, models: { GFS, ECMWF: { ...ECMWF, high: null } } })).toBe('资料不足')
  expect(shootingAdvice({ level, models })).not.toBe('预报分歧')
})
