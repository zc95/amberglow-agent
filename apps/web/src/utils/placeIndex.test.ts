import { expect, it } from 'vitest'
import {
  initializePlaces,
  childrenOf,
  places,
  locationFor,
  placeLabel,
  searchPlaces,
} from './placeIndex'

// 使用接口样例，完整目录的数量和层级由后端契约测试覆盖。
initializePlaces(
  [
    ['320000', '', '江苏省', '江苏', 'jiang su'],
    ['320500', '320000', '苏州市', '苏州', 'su zhou'],
    ['320506', '320500', '吴中区', '吴中区', 'wu zhong qu'],
    ['310000', '', '上海市', '上海', 'shang hai'],
    ['500000', '', '重庆市', '重庆', 'chong qing'],
    ['500101', '500000', '万州区', '万州区', 'wan zhou qu'],
    ['110000', '', '北京市', '北京', 'bei jing'],
    ['110105', '110000', '朝阳区', '朝阳区', 'chao yang qu'],
    ['220100', '', '长春市', '长春', 'chang chun'],
    ['220104', '220100', '朝阳区', '朝阳区', 'chao yang qu'],
    ['440500', '', '汕头市', '汕头', 'shan tou'],
    ['440513', '440500', '潮阳区', '潮阳区', 'chao yang qu'],
  ].map(([code, parent, name, short, syllables]) => ({
    code,
    parent,
    name,
    short,
    syllables,
    selectable: code !== '320000',
    lat: 0,
    lon: 0,
  })),
)

it('行政区代码统一用于导航和选点', () => {
  expect(childrenOf('320500')[0].code).toBe('320506')
  expect(locationFor('320500')?.name).toBe('苏州市')
  expect(locationFor('苏州')).toBeUndefined()
  expect(locationFor('320000')).toBeUndefined()
  expect(placeLabel('310000')).toBe('上海')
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
