import type { Field, Forecast, Frame, Layer, Model } from '../../api'
import { interpolateField } from './fieldScale'

export const overlays = { glow: '火烧云指数', low: '低云', mid: '中云', high: '高云' }
export type Overlay = keyof typeof overlays
export type Geo = [number, number] // 纬度、经度

/** 沿一条轴减少预报区外的空白，优先保留标记的安全边距。单位为屏幕像素。 */
export function coveragePan(
  start: number,
  end: number,
  size: number,
  pins: number[],
  before: number,
  after: number,
) {
  // 只能用另一侧视野外的预报区域填补缺口。视野平移时，标记在屏幕上反向移动。
  if (start > 0 && end > size)
    return Math.min(start, end - size, Math.max(0, Math.min(...pins) - before))
  if (end < size && start < 0)
    return -Math.min(size - end, -start, Math.max(0, size - after - Math.max(...pins)))
  return 0
}

export const glowColors = [
  '#62738a',
  '#e7c67a',
  '#ffba45',
  '#ff8139',
  '#ff5244',
  '#e42c61',
  '#be267f',
  '#902594',
  '#691d9a',
  '#421181',
]
/**
 * 提取当前图层的格点数组。
 * @param frame 区域预报帧
 * @param source 云量和火烧云指数使用的模式
 * @param key 目标气象图层
 */
export function field(frame: Frame, source: Model, key: Overlay): Field {
  return (key === 'glow' ? frame.glow?.[source] : frame.clouds[source]?.[key]) ?? []
}

export interface Reference {
  key: string
  location: Geo
  value: number | null
}

// 每场、每个模式只整理一次，避免为画布每个像素重复创建数组。
export function references(frame: Frame, source: Model): Reference[] {
  return Object.entries(frame.places ?? {}).map(([key, place]) => ({
    key,
    location: place.location,
    value: place.glow[source],
  }))
}

/** 地名参考点取独立预报，其他位置在一个格距内平滑融合，保留原始网格值。 */
export function read(
  frame: Frame,
  values: Field,
  [lat, lon]: Geo,
  local?: number | null,
  points: Reference[] = [],
) {
  const x = 0.5 + (lon - frame.center[1]) / 3.5
  const y = 0.5 - (lat - frame.center[0]) / 3
  if (x < 0 || x > 1 || y < 0 || y > 1) return NaN
  const steps = frame.size - 1
  const gx = x * steps,
    gy = y * steps
  const gridDistance2 = (gx - Math.round(gx)) ** 2 + (gy - Math.round(gy)) ** 2
  const base = interpolateField(values, frame.size, x, y)
  let total = 0,
    weight = 0
  // 原点优先使用当前卡片，多个相邻地点同时加权，结果与遍历顺序无关。
  for (let i = -1; i < points.length; i++) {
    const location = i < 0 ? frame.location : points[i].location
    const value = i < 0 ? local : points[i].value
    if (!location || (i < 0 && value == null)) continue
    const dy = ((lat - location[0]) * steps) / 3
    const dx = ((lon - location[1]) * steps) / 3.5
    const d2 = dx * dx + dy * dy
    if (d2 < 1e-18) return value ?? NaN
    if (d2 >= 1 || value == null || !Number.isFinite(value)) continue
    // 与格点重合时，参考点替代该格，避免靠近格点时权重抵消。
    const aligned =
      Math.abs(gx - dx - Math.round(gx - dx)) < 1e-9 && Math.abs(gy + dy - Math.round(gy + dy)) < 1e-9
    const w = ((aligned ? 1 : gridDistance2) * (1 - d2) ** 2) / d2
    weight += w
    total += value * w
  }
  return (base + total) / (1 + weight)
}

// 按初始太阳方位沿大圆弧取点，距离单位为千米。
/**
 * 根据方位与距离计算目的地坐标。
 * @param origin 起点纬度、经度
 * @param bearing 从正北顺时针计量的角度
 * @param km 沿地球表面的距离，单位为千米
 */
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

/**
 * 读取指定模式的一层云量。
 * @param models 场次的双模式预报
 * @param source 当前选择的模式
 * @param layer 低云、中云或高云
 */
export function layerValue(models: Forecast['models'], source: Model, layer: Layer) {
  return models[source][layer]
}
