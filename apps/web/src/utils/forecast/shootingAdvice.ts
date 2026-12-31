import type { Forecast } from '../../api'

// 比较两套低云量的绝对差，单位是百分点。任一模式缺测时不判断分歧。
export const lowCloudLimit = 15

/**
 * 计算两套预报低云量的绝对差，单位为百分点。
 * @param scene 包含两套模式低云量的场次对象
 */
export function lowCloudGap({ models }: Pick<Forecast, 'models'>) {
  const a = models.GFS.low
  const b = models.ECMWF.low
  return a == null || b == null ? null : Math.abs(a - b)
}

// 与服务端 shooting_advice 的远景拍摄参考线一致。
/**
 * 将能见度换算为适合展示的单位和远景提示。
 * @param m 水平能见度，单位为米，缺失时不判定等级
 */
export function visibilityMetric(m?: number | null) {
  if (m == null) return { value: '—', unit: '', hint: '资料不足' }
  return {
    value: m < 1000 ? Math.round(m).toString() : (m / 1000).toFixed(1),
    unit: m < 1000 ? 'm' : 'km',
    hint: m < 5000 ? '远景受限' : m < 10000 ? '远景偏朦胧' : '视程较好',
  }
}
/**
 * 区分有雾、无雾和资料缺失。
 * @param e 含地面天气字段的预报对象
 */
export function fog(e: Pick<Forecast, 'surface'>) {
  const flag = e.surface?.fog
  return flag == null ? '—' : flag ? '有雾' : '无雾'
}
