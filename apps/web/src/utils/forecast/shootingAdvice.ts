import type { Forecast } from '../../api'

type Scene = Pick<Forecast, 'models' | 'level' | 'shooting'>

// 比较两套低云量的绝对差，单位是百分点。任一模式缺测时不判断分歧。
export const lowCloudLimit = 15

/**
 * 计算两套预报低云量的绝对差，单位为百分点。
 * @param scene 包含两套模式低云量的场次对象
 */
export function lowCloudGap({ models }: Pick<Scene, 'models'>) {
  const a = models.GFS.low
  const b = models.ECMWF.low
  return a == null || b == null ? null : Math.abs(a - b)
}

/**
 * 为场次选择拍摄建议标签。
 * @param scene 包含模式数据、预报等级及可选拍摄建议的场次
 */
export function shootingAdvice(scene: Scene) {
  // 优先采用服务端综合天气后的建议。只有旧数据缺少该字段时才通过云层等级推断。
  if (scene.shooting) return scene.shooting.label
  switch (scene.level) {
    case '较有利':
      return '值得期待'
    case '一般':
      return '可以关注'
    case '较不利':
      return '条件不佳'
    default: {
      const missing = Object.values(scene.models).some(
        (m) => m.low == null || m.mid == null || m.high == null,
      )
      if (missing) return '资料不足'
      return (lowCloudGap(scene) ?? 0) > lowCloudLimit ? '预报分歧' : '待确认'
    }
  }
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
