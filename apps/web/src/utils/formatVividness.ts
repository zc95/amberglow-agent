// 卡片与地图使用同一组分档下限。缺测返回 -1，低于微烧阈值的有效读数返回 0。
export const levels = [0, 0.01, 0.05, 0.2, 0.4, 0.6, 0.8]
/**
 * 返回鲜艳度分档下标。
 * @param value 0 到 1 的显色指数，null 表示缺测
 */
export function glowBand(value: number | null) {
  return value == null ? -1 : levels.filter((n) => n <= value).length - 1
}

/**
 * 以三位小数展示指数，缺测显示横线。
 * @param value 未经百分比转换的鲜艳度指数
 */
export function formatVividness(value: number | null | undefined) {
  return value == null || !Number.isFinite(value) ? '—' : value.toFixed(3)
}
