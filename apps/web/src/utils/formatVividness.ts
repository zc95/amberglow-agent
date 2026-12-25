import type { VividnessBand } from '../types/api'

// 地图选点在浏览器内插值，按当前快照下发的分档表取简称。
export function grade(value: number | null, bands: VividnessBand[]) {
  return bands[glowBand(value, bands)]?.short_label ?? '资料不足'
}
/**
 * 返回鲜艳度分档下标。
 * @param bands 后端按下限升序提供的分档表
 * @param value 0 到 2.5 的显色指数，null 表示缺测
 */
export function glowBand(value: number | null, bands: VividnessBand[]) {
  if (value == null || !Number.isFinite(value)) return -1
  // 地图每个采样点都会调用，避免逐档重复格式化和创建临时数组。
  const rounded = Number(value.toFixed(3))
  for (let i = bands.length - 1; i >= 0; i--) {
    if (rounded >= bands[i].lower) return i
  }
  return -1
}

/**
 * 以三位小数展示指数，缺测显示横线。
 * @param value 未经百分比转换的鲜艳度指数
 */
export function formatVividness(value: number | null | undefined) {
  return value == null || !Number.isFinite(value) ? '—' : value.toFixed(3)
}
