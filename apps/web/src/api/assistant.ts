import { request } from './http'
import { readStream } from './sse'
import type { Forecast, TraceStep, Answer, QuestionExample } from '../types/api'

let examplesRequest: Promise<QuestionExample[]> | undefined

// 同一页面复用题库请求，失败时清除缓存，允许下次挂载重试。
export function getChatExamples() {
  examplesRequest ??= request<QuestionExample[]>({ url: '/chat/examples', method: 'GET' }).catch(
    (error) => {
      examplesRequest = undefined
      throw error
    },
  )
  return examplesRequest
}

// 只提交场次引用，服务端按快照读取气象数据，避免重复传输整份预报。
/**
 * 提取后端定位场次所需的最小字段。
 * @param e 选中场次，包含日期、早晚和模式
 * @param id 所属预报快照的标识
 */
function refBody(e: Forecast, id: string) {
  return { snapshot_id: id, day: e.day, period: e.period, forecast_model: e.forecast_model ?? 'ECMWF' }
}

export function decideForget(e: Forecast, id: string, revision: string, confirm: boolean) {
  return request<void>({
    url: '/chat/memory/forget',
    method: 'POST',
    data: { ...refBody(e, id), revision, confirm },
  })
}

// 带场次只清空这一场，不带场次则同时清空跨场偏好。
export function clearChat(scene?: Forecast) {
  return request<void>({
    url: '/chat/memory',
    method: 'DELETE',
    params: scene ? { city: scene.city, day: scene.day, period: scene.period } : undefined,
  })
}

/**
 * 提交提问，流式接收步骤并返回最终回答。
 * @param e 问答关联的场次
 * @param id 预报快照标识
 * @param question 去掉首尾空白后的问题
 * @param signal 停止生成或卸载组件时触发的取消信号
 * @param progress 逐条接收处理步骤的回调
 * @param append 追加模型本次生成的正文片段
 */
export async function streamAnswer(
  e: Forecast,
  id: string,
  question: string,
  signal: AbortSignal,
  progress: (step: TraceStep) => void,
  append: (text: string) => void,
): Promise<Answer> {
  const ref = refBody(e, id)
  return readStream<Answer, Answer | TraceStep | { delta: string }>(
    '/chat',
    signal,
    // 每条 SSE 事件都会进入这里，只有最终回答会结束这一轮问答。
    (event) => {
      // answer 是完整正文和用量等信息，直接交给会话存储。
      if ('answer' in event) return event
      // delta 只包含本次新增的文字，step 则用于展示处理进度。
      if ('delta' in event) append(event.delta)
      else if ('step' in event) progress(event)
    },
    // 服务端用 HttpOnly Cookie 恢复上下文，回看记录永不回传。
    { ...ref, question },
  )
}
