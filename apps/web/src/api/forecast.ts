import { request, messages } from './http'
import type { City, Summary } from '../types/api'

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
  const response = await request(
    '/evaluation/' + encodeURIComponent(city) + '?refresh=' + refresh,
    undefined,
    signal,
  )
  // 进度事件只更新加载状态，收到完整快照后才能替换当前页面数据。
  for await (const event of messages(response)) {
    if (event.stage) progress(event.stage)
    if (event.snapshot) return event
  }
  // 流结束却没有拿到快照时按中断处理，不能把最后一条进度当成预报。
  throw new Error('预报连接中断')
}
