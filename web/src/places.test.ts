import { expect, it } from 'vitest'
import { childrenOf, places, placeLabel, searchPlaces } from './places'

it('区划树和原始地点兼容', () => {
  expect(childrenOf('')).toHaveLength(34)
  expect(places.get('320500')?.key).toBe('苏州')
  expect(placeLabel('上海')).toBe('上海')
  expect(placeLabel('500101')).toBe('重庆 · 万州区')
  for (const p of places.values()) if (p.parent && !places.has(p.parent)) throw Error(p.name)
})

it('按拼音、首字母、行政区名称和编码离线匹配', () => {
  for (const q of ['苏州吴中', '江苏省苏州市吴中区', 'szwz', 'Wuzhongqu', '320506']) {
    expect(searchPlaces(q)[0].code).toBe('320506')
  }
  expect(searchPlaces('朝阳区').map((p) => p.code)).toEqual(['110105', '220104'])
  expect(searchPlaces('chaoyangqu').map((p) => p.code)).toEqual(['110105', '220104', '440513'])
})
