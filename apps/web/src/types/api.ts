// code 用于行政区层级，key 用于预报查询。部分节点只负责导航，不能直接选为预报地点。
export interface PlaceRecord {
  code: string
  key: string
  parent: string
  name: string
  short: string
  lat: number
  lon: number
  selectable: boolean
  syllables: string
}
export type City = string
// 云量用百分数表示。null 是缺测，0 是有效读数，渲染时要分别处理。
export interface Layers {
  low: number | null
  mid: number | null
  high: number | null
  wind: number | null
}
export type Period = 'morning' | 'evening'
export const forecastModels = ['GFS', 'ECMWF'] as const
// 从只读元组推导联合类型，让模式选择器的选项与允许传给接口的值同步。
export type Model = (typeof forecastModels)[number]
export type Layer = 'low' | 'mid' | 'high'
// 格点为 null 表示缺测，0 表示有观测值或预报值，渲染时必须区分。
export type Field = (number | null)[]
// 一帧对应一个场次。各图层用相同的行列顺序，便于在同一机位切换模式。
export interface Frame {
  places?: Record<City, { location: [number, number]; glow: Record<Model, number | null> }>
  size: number
  center: [number, number]
  location?: [number, number] | null
  cloud_at: string | null
  air_at: string | null
  fire: Field
  glow?: Record<Model, Field>
  clouds: Record<Model, Record<Layer, Field>>
}
export interface VividnessBand {
  // lower 用于原始场插值和着色，percent 为该档对外展示的整数指数下限。
  lower: number
  percent: number
  label: string
  short_label: string
}
export interface ModelOutlook {
  level: string
  reason: string
  score: number | null
  vividness: string | null
  vividness_short: string | null
  // 云量足以计算，但部分辅助预报缺失。
  provisional?: boolean
  vividness_index: number | null
  shooting?: { label: string; conditions: string; summary: string }
}
export interface Forecast extends ModelOutlook {
  forecast_model?: Model | null
  outlooks: Record<Model, ModelOutlook>
  precipitation_end: string
  sunward_pm2_5: number | null
  surface: {
    pm2_5: number | null
    visibility_m: number | null
    precipitation_probability: number | null
    precipitation_type?: string | null
    fog: boolean | null
  }
  aod: number | null
  vividness_by_model: Record<Model, number | null>
  aod_label: string | null
  trend: { time: string; models: Record<Model, Layers> }[]
  city: City
  day: string
  period: Period
  solar: string
  light: {
    golden: [string, string]
    blue: [string, string]
  }
  start: string
  end: string
  valid_at: string
  bearing: number
  direction: string
  models: Record<Model, Layers>
  version: string
}
// 同一批场次共享快照 ID，地图和问答通过它回查用户打开页面时的预报。
export interface Snapshot {
  id: string
  city: City
  fetched_at: string
  cloud_at?: string | null
  surface_at?: string | null
  reference_runs?: Partial<Record<Model | 'CAMS', string>>
  vividness_bands: VividnessBand[]
  events: Forecast[]
  frames: Frame[]
  grid: [number, number]
}
export interface QuestionExample {
  topic: string
  label: string
  question: string
}

export interface Summary {
  snapshot: Snapshot
  status: 'live' | 'cache' | 'stale' | 'unavailable'
}
export interface Card {
  id: string
  title: string
  answer: string
  limit: string
  sources: { title: string; url: string }[]
  questions: string
}
// 记录服务端公开的执行阶段，耗时从本轮分析开始累计。
export interface Citation {
  number: number
  title: string
  document_id: number
  chunk_id: number
  section_line: number | null
  page_start: number | null
  page_end: number | null
  excerpt: string
  urls: string[]
}
export interface TraceStep {
  tool_call_id?: string
  pending?: boolean
  retrieval?: {
    vector: number
    keyword: number
    fused: number
    reranked: number
    selected: number
    release: number
  }
  method?: string
  step: string
  detail: string
  ms: number
  warning: boolean
}
export const questionLimit = 100
// 只跨场景保存这五类偏好，场次和预报不放在这里。
export interface Profile {
  equipment?: string
  experience?: string
  preference?: string
  habit?: string
  response_style?: string
}
export type ProfilePatch = { [K in keyof Profile]?: string | null }
export interface Answer {
  citations?: Citation[]
  // 只在收到完整回答时应用。写入对话记录前拆出，避免每个场次都留一份旧偏好。
  profile_patch?: ProfilePatch
  // 本轮是否在等用户补充条件。兼容本地已保存的旧回答。
  clarification?: boolean
  // 本轮结束后的完整摘要。空对象表示已无记忆，不能回退到更早的摘要。
  memory?: { equipment?: string; preference?: string; experience?: string; summary?: string }
  // 摘要用量已计入本轮总量。旧记录没有这个字段，提取失败时不推进压缩位置。
  memory_usage?: { calls: number; tokens: number | null; updated: boolean }
  // 用户要求遗忘时，从下一轮开始重新累计近期原话。
  reset_history?: boolean
  topic?: (Pick<Forecast, 'day' | 'period'> & { nearby_names?: string[] }) | null
  trace: TraceStep[]
  elapsed_ms: number
  tokens: number | null
  answer: string[]
  mode: string
  steps: string[]
  card: Card | null
}
export interface ConversationTurn {
  question: string
  result: Answer
}

export interface BaseMap {
  land: number[][][][]
  lakes: number[][][][]
  rivers: number[][][]
  boundaries: number[][][]
}
