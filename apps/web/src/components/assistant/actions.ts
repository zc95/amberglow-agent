import { z } from 'zod'
import type { Forecast } from '../../types/api'
import type { useForecastStore } from '../../stores/forecastStore'
import { sceneSchema, placeKey } from './cards'

const index = z.int().min(0).max(100)
const switchSchema = z.strictObject({
  id: z.uuid(),
  name: z.literal('switch_forecast'),
  target: sceneSchema.extend({ city: placeKey, end: z.iso.datetime({ offset: true }) }).strict(),
  glow: z.strictObject({ GFS: index, ECMWF: index }).optional(),
})
export type PageAction = z.infer<typeof switchSchema>
type ForecastTarget = PageAction['target']

// 类型来自校验后的协议。只执行本地登记的函数，模型不能指定脚本或 DOM 选择器。
export const actions = {
  switch_forecast: (sky: ReturnType<typeof useForecastStore>, target: ForecastTarget) =>
    sky.switchForecast(target),
}

export function resolveAction(raw: unknown, current: Forecast) {
  const action = switchSchema.safeParse(raw).data
  if (!action) return
  const { city, day, period, forecast_model } = action.target
  const sameScene = city === current.city && day === current.day && period === current.period
  if (sameScene) {
    const from = current.forecast_model
    if (!from || !action.glow || action.glow[forecast_model] <= action.glow[from]) return
  } else if (action.glow) return
  return action
}
