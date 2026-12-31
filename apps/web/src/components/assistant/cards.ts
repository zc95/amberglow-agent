import { z } from 'zod'
import { forecastModels } from '../../types/api'
import { locationFor } from '../../utils/placeIndex'
import NearbyComparison from './NearbyComparison.vue'

export const sceneSchema = z.object({
  day: z.iso.date(),
  period: z.enum(['morning', 'evening']),
  forecast_model: z.enum(forecastModels),
})
export const placeKey = z.string().refine((key) => !!locationFor(key))
const reading = z.object({
  key: placeKey,
  source: z.enum(['地点预报', '地图插值估算', '暂无数据', '查询超时']),
  glow_index: z.int().min(0).max(100).nullable(),
})
const comparison = sceneSchema.extend({
  preview: z.boolean().optional(),
  readings: z
    .array(reading)
    .min(1)
    // 同场次可合并城市和区县两批读数，每批最多 5 个地点。
    .max(10)
    .refine((rows) => new Set(rows.map((r) => r.key)).size === rows.length)
    // 仅排序校验后的副本，缺测排在有效的零值之后，地图与卡片使用相同顺序。
    .transform((rows) => rows.sort((a, b) => (b.glow_index ?? -1) - (a.glow_index ?? -1))),
})
export type Comparison = z.infer<typeof comparison>

// 只有本地登记的组件可以渲染。类型和版本一起匹配，旧记录或未知数据保留正文。
const registry = new Map([['nearby_glow@1', { schema: comparison, component: NearbyComparison }]])

export function resolveCards(raw: unknown) {
  if (!Array.isArray(raw)) return []
  return raw.flatMap((item, index) => {
    if (typeof item?.type !== 'string' || !Number.isInteger(item.version)) return []
    const id = item.type + '@' + item.version
    const entry = registry.get(id)
    const parsed = entry?.schema.safeParse(item.data)
    if (!entry || !parsed?.success) return []
    return [{ key: id + ':' + index, component: entry.component, data: parsed.data }]
  })
}
