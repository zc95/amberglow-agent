import { readStream } from './sse'
import type { City, Summary } from '../types/api'
import { locationFor } from '../utils/placeIndex'

/**
 * 读取评估事件流，返回完整的预报摘要。
 * @param city 城市或区县查询键
 * @param refresh 是否主动检查数据更新
 * @param signal 由调用方控制取消和超时
 * @param progress 收到阶段号时更新进度的回调
 */
export async function evaluate(
  city: City,
  refresh: boolean,
  signal: AbortSignal,
  progress: (n: number) => void,
): Promise<Summary> {
  // 页面和历史记录沿用地点 key，仅在请求预报时换成目录里的行政区划代码。
  const place = locationFor(city)
  if (!place) throw new Error('请从地点列表中选择城市或区县')

  return readStream<Summary, Summary | { stage: number }>(
    `/forecast/${place.code}?refresh=${refresh}`,
    signal,
    // 阶段事件只刷新进度条，收到 snapshot 才替换页面上的预报。
    (event) => {
      if ('snapshot' in event) return event
      progress(event.stage)
    },
  )
}
