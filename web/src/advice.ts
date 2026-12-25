import type { Forecast } from './api'

type Scene = Pick<Forecast, 'models' | 'level' | 'shooting'>

export function formatVividness(value: number | null | undefined) {
  return value == null || !Number.isFinite(value) ? '—' : value.toFixed(3)
}

export const lowCloudLimit = 15

export function lowCloudGap({ models }: Pick<Scene, 'models'>) {
  const a = models.GFS.low
  const b = models.ECMWF.low
  return a == null || b == null ? null : Math.abs(a - b)
}

export function shootingAdvice(scene: Scene) {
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
export function visibilityMetric(m?: number | null) {
  if (m == null) return { value: '—', unit: '', hint: '资料不足' }
  return {
    value: m < 1000 ? Math.round(m).toString() : (m / 1000).toFixed(1),
    unit: m < 1000 ? 'm' : 'km',
    hint: m < 5000 ? '远景受限' : m < 10000 ? '远景偏朦胧' : '视程较好',
  }
}
export function fog(e: Pick<Forecast, 'surface'>) {
  const flag = e.surface?.fog
  return flag == null ? '—' : flag ? '有雾' : '无雾'
}
