import { expect, test } from 'vitest'
import { cloudColor, interpolateField, band } from './fieldScale'
import { along, coveragePan, read, field, references } from './regionGrid'
import { grade } from '../formatVividness'
import type { Frame } from '../../api'

test('定位只消除可填补的空白，左右和上下均为全部标记留出操作空间', () => {
  expect(coveragePan(30, 770, 640, [320], 60, 110)).toBe(30)
  expect(coveragePan(-150, 590, 640, [320], 60, 110)).toBe(-50)
  expect(coveragePan(80, 710, 640, [75, 260], 60, 110)).toBe(15)
  expect(coveragePan(-700, 200, 350, [180, 290], 130, 42)).toBe(-18)
  expect(coveragePan(70, 365, 350, [170], 130, 42)).toBe(15)
  expect(coveragePan(20, 310, 350, [170], 130, 42)).toBe(0)
  expect(coveragePan(-200, 500, 350, [170], 130, 42)).toBe(0)
})

test('云量色格缺测、晴空和满云不同', () => {
  expect(cloudColor(null)).toEqual({})
  expect(cloudColor(100).color).toBe('#fff')
  expect(cloudColor(100).color).not.toEqual(cloudColor(0).color)
})
// 用小网格手算权重，分别覆盖有效零值和缺测占比过高的情况。
test('双线性插值保留零值和无有效资料的区域', () => {
  const field = [0, 60, null, null]
  expect(interpolateField(field, 2, 0, 0)).toBe(0)
  expect(interpolateField(field, 2, 0.5, 0)).toBe(30)
  expect(interpolateField(field, 2, 0.5, 0.5)).toBeNaN()
  expect(interpolateField(field, 2, 1, 1)).toBeNaN()
})

test('图例两端封顶，低云和走势共用分档', () => {
  expect(band('cloud', 110)).toBe(band('cloud', 100))
  expect(band('cloud', 100)).toBeDefined()
  expect(band('cloud', 0)).not.toEqual(band('cloud', 10))
  expect(band('cloud', 80)).toBe(cloudColor(80).backgroundColor)
})

test('日出日落方向按初始方位角和大圆距离计算', () => {
  const east = along([31, 120], 117, 100),
    west = along([31, 120], 243, 100)
  expect(east[0]).toBeLessThan(31)
  expect(east[1]).toBeGreaterThan(120)
  expect(west[1]).toBeLessThan(120)
  expect(along([31, 120], 0, 111.195)[0]).toBeCloseTo(32, 3)
})
test('双模式格点保留缺测，超出区域不外推', () => {
  const f = {
    center: [31, 120],
    size: 2,
    glow: { GFS: [0.3, null, 0, 0], ECMWF: [0.7, 0.3, 0, 0] },
  } as Frame
  const values = field(f, 'GFS', 'glow')
  expect(field(f, 'ECMWF', 'glow')).toEqual([0.7, 0.3, 0, 0])
  expect(values).toEqual([0.3, null, 0, 0])
  expect(read(f, values, [32.5, 118.25])).toBe(0.3)
  expect(read(f, values, [31, 122])).toBeNaN()
})

test('地图按快照返回的下限取简称，边界使用展示精度', () => {
  const bands = [
    { lower: 0, label: '低档全称', short_label: '低档' },
    { lower: 0.35, label: '高档全称', short_label: '高档' },
  ]
  expect(grade(0, bands)).toBe('低档')
  expect(grade(0.349, bands)).toBe('低档')
  expect(grade(0.3499, bands)).toBe('高档')
  expect(grade(0.35, bands)).toBe('高档')
  expect(grade(null, bands)).toBe('资料不足')
})

test('吴中区本地鲜艳度与主卡一致，周边格点保留原值', () => {
  const origin: [number, number] = [31.2636, 120.6321]
  const f = { size: 7, center: [31.5, 120.75], location: origin } as Frame
  const values = Array<number>(49).fill(0)
  values[30] = 0.2625
  values[31] = 0.0125
  values[32] = 0.7575
  expect(read(f, values, origin, null)).toBeCloseTo(0.0298, 4)
  expect(read(f, values, origin, 0)).toBe(0)
  expect(read(f, values, origin, 0.862)).toBe(0.862)
  expect(read(f, values, [31, 120.75 - 7 / 12], 0)).toBeCloseTo(0.2625)
  expect(read(f, values, [31, 120.75 + 7 / 12], 0)).toBeCloseTo(0.7575)
})

test('本地与格点重合时相邻读数平滑过渡', () => {
  const f = { size: 7, center: [31, 120], location: [31, 120] } as Frame
  expect(read(f, Array(49).fill(1), [31.0001, 120], 0)).toBeCloseTo(0, 5)
})

test('长兴和无锡使用各自的预报，邻近色带平滑过渡，保留原点、零值和缺测', () => {
  const f = {
    size: 7,
    center: [31.5, 120.75],
    location: [31.3, 120.6],
    places: {
      '330522': { location: [31.027, 119.9112], glow: { GFS: 0.062, ECMWF: 0 } },
      '320200': { location: [31.4911, 120.3119], glow: { GFS: 0.025, ECMWF: null } },
    },
  } as unknown as Frame
  const field = Array(49).fill(1.2)
  const gfs = references(f, 'GFS')
  const ec = references(f, 'ECMWF')
  expect(read(f, field, [31.027, 119.9112], 0.01, gfs)).toBe(0.062)
  expect(read(f, field, [31.027, 119.9112], 0, ec)).toBe(0)
  expect(read(f, field, [31.4911, 120.3119], 0.01, gfs)).toBe(0.025)
  expect(read(f, field, [31.4911, 120.3119], 0, ec)).toBeNaN()
  expect(read(f, field, [31.028, 119.91], 0.01, gfs)).toBeCloseTo(0.062, 3)
  expect(read(f, field, [31.3, 120.6], 0.01, gfs)).toBe(0.01)
  expect(read(f, field, [31.5, 120.75], 0.01, gfs)).toBe(1.2)
})
