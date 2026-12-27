import type { VividnessBand } from '../types/api'

// 地图选点在浏览器内插值，按当前快照下发的分档表取简称。
export function grade(value: number | null, bands: Pick<VividnessBand, 'lower' | 'short_label'>[]) {
  return bands[glowBand(value, bands)]?.short_label ?? '资料不足'
}
/**
 * 返回鲜艳度分档下标。
 * @param bands 后端按下限升序提供的分档表
 * @param value 0 到 2.5 的显色指数，null 表示缺测
 */
export function glowBand(value: number | null, bands: Pick<VividnessBand, 'lower'>[]) {
  if (value == null || !Number.isFinite(value)) return -1
  // 地图每个采样点都会调用，避免逐档重复格式化和创建临时数组。
  const rounded = Number(value.toFixed(3))
  for (let i = bands.length - 1; i >= 0; i--) {
    if (rounded >= bands[i].lower) return i
  }
  return -1
}

// 先按原始值确定分档，再在档内做整数映射。与服务端提示共用快照中的百分比下限。
// 保留原始值参与地图插值，防止在非线性转换后插值导致地图色块偏移。
export function formatVividness(value: number | null, bands: VividnessBand[]) {
  const index = glowBand(value, bands)
  if (index < 0 || value == null) return '—'
  const start = bands[index]
  const end = bands[index + 1] ?? { lower: 2.5, percent: 100 }
  const left = Math.round(start.lower * 1000)
  const width = Math.round(end.lower * 1000) - left
  const units = Math.round(Number(value.toFixed(3)) * 1000)
  const offset = Math.floor(((units - left) * (end.percent - start.percent)) / width)
  return Math.min(100, start.percent + offset) + '%'
}

// 分档区间包含两端。很低只有 0% 一个值，最高一档覆盖至 100%。
export function percentRange(bands: VividnessBand[], index: number) {
  const start = bands[index].percent
  const end = (bands[index + 1]?.percent ?? 101) - 1
  return start === end ? start + '%' : start + '%～' + end + '%'
}
