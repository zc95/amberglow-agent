import { readStream } from './sse'
import type { City, Summary } from '../types/api'
import { locationFor } from '../utils/placeIndex'

/**
 * 读取评估事件流，返回完整的预报摘要。
 * @param city 城市或区县查询键
 * @param signal 由调用方控制取消和超时
 * @param progress 收到阶段号时更新进度的回调
 */
export async function evaluate(
  city: City,
  signal: AbortSignal,
  progress: (n: number) => void,
): Promise<Summary> {
  if (!locationFor(city)) throw new Error('请从地点列表中选择城市或区县')

  return readStream<Summary, Summary | { stage: number }>(
    `/forecast/${city}`,
    signal,
    // 阶段事件只刷新进度条，收到 snapshot 才替换页面上的预报。
    (event) => {
      if ('snapshot' in event) return event
      progress(event.stage)
    },
  )
}
