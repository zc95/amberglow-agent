export type City = string
export interface Layers {
  low: number | null
  mid: number | null
  high: number | null
  wind: number | null
}
export type Period = 'morning' | 'evening'
export const forecastModels = ['GFS', 'ECMWF'] as const
export type Model = (typeof forecastModels)[number]
export type Layer = 'low' | 'mid' | 'high'
export type Field = (number | null)[]
export interface Frame {
  size: number
  center: [number, number]
  location?: [number, number] | null
  cloud_at: string | null
  air_at: string | null
  aod: Field
  fire: Field
  glow?: Record<Model, Field>
  clouds: Record<Model, Record<Layer, Field>>
}
export interface ModelOutlook {
  level: string
  reason: string
  score: number | null
  vividness: string | null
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
export interface Snapshot {
  id: string
  city: City
  fetched_at: string
  cloud_at?: string | null
  surface_at?: string | null
  reference_runs?: Partial<Record<Model | 'CAMS', string>>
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
  examples?: QuestionExample[]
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
export interface TraceStep {
  method?: string
  step: string
  detail: string
  ms: number
  warning: boolean
}
export const questionLimit = 100
export interface Answer {
  topic?: (Pick<Forecast, 'day' | 'period'> & { nearby_names?: string[] }) | null
  trace: TraceStep[]
  elapsed_ms: number
  tokens: number | null
  answer: string[]
  mode: string
  steps: string[]
  card: Card | null
}
export function refBody(e: Forecast, id: string) {
  return { snapshot_id: id, day: e.day, period: e.period, forecast_model: e.forecast_model ?? 'ECMWF' }
}
async function request(path: string, body?: object, signal?: AbortSignal) {
  const r = await fetch('/api' + path, {
    signal,
    ...(body
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
      : {}),
  })
  if (!r.ok) {
    const detail = (await r.json().catch(() => ({}))).detail
    throw new Error(typeof detail === 'string' ? detail : '请求失败，请重试')
  }
  return r
}
export async function get<T>(path: string, body?: object): Promise<T> {
  return (await request(path, body, AbortSignal.timeout(26000))).json()
}
export interface ConversationTurn {
  question: string
  result: Answer
}
export async function stream(
  e: Forecast,
  id: string,
  question: string,
  turns: ConversationTurn[],
  signal: AbortSignal,
  progress: (step: TraceStep) => void,
): Promise<Answer> {
  const ref = refBody(e, id)
  const history = turns.slice(-3).map(({ question, result }) => ({
    ...ref,
    question,
    topic: result.topic,
    answer: Array.from(result.answer.join('\n')).slice(0, 72).join(''),
  }))
  const response = await request('/analysis', { ...ref, question, history }, signal)
  for await (const event of messages(response)) {
    if (event.step) progress(event)
    if (event.answer) return event
  }
  throw new Error('分析连接中断，请重试')
}
export async function evaluate(
  city: City,
  refresh: boolean,
  signal: AbortSignal,
  progress: (n: number) => void,
): Promise<Summary> {
  const response = await request(
    '/evaluation/' + encodeURIComponent(city) + '?refresh=' + refresh,
    undefined,
    signal,
  )
  for await (const event of messages(response)) {
    if (event.stage) progress(event.stage)
    if (event.snapshot) return event
  }
  throw new Error('预报连接中断')
}
async function* messages(response: Response) {
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) return
    buffer += value
    const parts = buffer.split('\n\n')
    buffer = parts.pop()!
    for (const part of parts) {
      if (!part.startsWith('data: ')) continue
      const event = JSON.parse(part.slice(6))
      if (event.error) throw new Error(event.error)
      yield event
    }
  }
}
