import type { Field, Forecast, Frame, Layer, Model } from '../api'
import { interpolateField } from './field'

export const overlays = { glow: '火烧云鲜艳度', low: '低云', mid: '中云', high: '高云', aod: 'AOD' }
export type Overlay = keyof typeof overlays
export type Geo = [number, number] // 纬度、经度
export const levels = [0, 0.01, 0.05, 0.2, 0.4, 0.6, 0.8]
export const glowColors = ['#62738a', '#e7c67a', '#ffba45', '#ff8139', '#ff5244', '#e42c61', '#be267f']
export const gradeNames = ['很低', '微烧', '小烧', '小到中烧', '中烧', '中到大烧', '大烧']
export function glowBand(value: number | null) {
  return value == null ? -1 : levels.filter((n) => n <= value).length - 1
}
export function grade(value: number | null) {
  return value == null ? '资料不足' : gradeNames[glowBand(value)]
}

export function field(frame: Frame, source: Model, key: Overlay): Field {
  if (key === 'aod') return frame.aod
  return (key === 'glow' ? frame.glow?.[source] : frame.clouds[source]?.[key]) ?? []
}

export function read(frame: Frame, values: Field, [lat, lon]: Geo, local?: number | null) {
  const x = 0.5 + (lon - frame.center[1]) / 3.5
  const y = 0.5 - (lat - frame.center[0]) / 3
  if (x < 0 || x > 1 || y < 0 || y > 1) return NaN
  const base = interpolateField(values, frame.size, x, y)
  if (!frame.location || local == null || !Number.isFinite(local)) return base
  const [lat0, lon0] = frame.location
  const steps = frame.size - 1
  // 在一个格距内做局部反距离加权。到城市参考点时完全采用本地值，
  // 到其他原始格点时本地权重为零。缺测区域不向外填充。
  const d2 = (((lat - lat0) / 3) ** 2 + ((lon - lon0) / 3.5) ** 2) * steps ** 2
  if (d2 === 0) return local
  if (d2 >= 1 || !Number.isFinite(base)) return base
  const gx = x * steps,
    gy = y * steps
  const gridDistance2 = (gx - Math.round(gx)) ** 2 + (gy - Math.round(gy)) ** 2
  // 参考点与格点重合时不重复计权，避免紧邻参考点的读数跳变。
  const ax = (0.5 + (lon0 - frame.center[1]) / 3.5) * steps
  const ay = (0.5 - (lat0 - frame.center[0]) / 3) * steps
  const aligned = Math.abs(ax - Math.round(ax)) < 1e-9 && Math.abs(ay - Math.round(ay)) < 1e-9
  const weight = (aligned ? 1 : gridDistance2) * (1 - d2) ** 2
  return base + ((local - base) * weight) / (weight + d2)
}

// 按初始太阳方位沿大圆弧取点，距离单位为千米。
export function along(origin: Geo, bearing: number, km: number): Geo {
  const rad = Math.PI / 180
  const phi = origin[0] * rad,
    angle = bearing * rad,
    d = km / 6371
  const lat = Math.asin(Math.sin(phi) * Math.cos(d) + Math.cos(phi) * Math.sin(d) * Math.cos(angle))
  return [
    lat / rad,
    origin[1] +
      Math.atan2(
        Math.sin(angle) * Math.sin(d) * Math.cos(phi),
        Math.cos(d) - Math.sin(phi) * Math.sin(lat),
      ) /
        rad,
  ]
}

export function layerValue(models: Forecast['models'], source: Model, layer: Layer) {
  return models[source][layer]
}
