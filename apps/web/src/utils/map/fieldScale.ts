import type { Field } from '../../api'

// 地图、图例与逐时表共用分档。AOD 在 1 以上保持最高档。
export const scales = {
  cloud: {
    max: 100,
    colors: [
      '#f8fbff',
      '#e3f1fe',
      '#c9e3fc',
      '#a9d1fa',
      '#84b7f2',
      '#629be4',
      '#558cde',
      '#345db1',
      '#344e9c',
      '#2c397e',
    ],
    line: '#27559d',
  },
  aod: {
    max: 1,
    colors: [
      '#e6faf6',
      '#b9ebe3',
      '#77d7c4',
      '#49bcb3',
      '#f6e496',
      '#f9c571',
      '#f99964',
      '#dd6653',
      '#b74256',
      '#792c56',
    ],
    line: '#704f43',
  },
}
export type Kind = keyof typeof scales

/**
 * 按等宽区间取色并限制在色带范围内。
 * @param kind 云量或气溶胶色标
 * @param value 对应的云量百分数或无量纲 AOD
 */
export function band(kind: Kind, value: number) {
  const { colors, max } = scales[kind]
  return colors[Math.max(0, Math.min(colors.length - 1, Math.floor((value * colors.length) / max)))]
}

/**
 * 同步确定单元格背景和前景对比色。
 * @param value 云量百分数，缺测时不设置颜色
 */
export function cloudColor(value: number | null) {
  if (value == null) return {}
  return { backgroundColor: band('cloud', value), color: value >= 70 ? '#fff' : '#142b4e' }
}
/**
 * 对一个网格单元做双线性插值，有效权重不足时返回 NaN。
 * @param values 按行展开的采样值，允许缺测
 * @param gridSize 每行和每列的采样点数
 * @param u 从西向东的相对位置，范围 0 到 1
 * @param v 从北向南的相对位置，范围 0 到 1
 */
export function interpolateField(values: Field, gridSize: number, u: number, v: number) {
  const x = u * (gridSize - 1)
  const y = v * (gridSize - 1)
  // 最右边和最下边也要落在有效单元内，此时局部坐标为 1，右侧或下侧顶点仍可访问。
  const col = Math.min(gridSize - 2, Math.floor(x))
  const row = Math.min(gridSize - 2, Math.floor(y))
  const index = row * gridSize + col
  const tx = x - col
  const ty = y - row
  const ids = [index, index + 1, index + gridSize, index + gridSize + 1]
  // 按左上、右上、左下、右下排列四个权重，顺序必须与上方顶点下标一一对应。
  const weights = [(1 - tx) * (1 - ty), tx * (1 - ty), (1 - tx) * ty, tx * ty]
  let sum = 0,
    weight = 0
  for (let i = 0; i < 4; i++) {
    const value = values[ids[i]]
    if (value != null) {
      sum += weights[i] * value
      weight += weights[i]
    }
  }
  // 有效采样点权重不超过一半的区域留空，缺测不计作 0。
  return weight > 0.5 ? sum / weight : NaN
}
