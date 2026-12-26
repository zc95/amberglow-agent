import { get, request, messages } from './http'
import type { Forecast, ConversationTurn, TraceStep, Answer, QuestionExample } from '../types/api'

let examplesRequest: Promise<QuestionExample[]> | undefined

// 同一页面复用题库请求，失败时清除缓存，允许下次挂载重试。
export function getChatExamples() {
  examplesRequest ??= get<QuestionExample[]>('/chat/examples').catch((error) => {
    examplesRequest = undefined
    throw error
  })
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
/**
 * 提交提问，流式接收步骤并返回最终回答。
 * @param e 问答关联的场次
 * @param id 预报快照标识
 * @param question 去掉首尾空白后的问题
 * @param turns 同快照同模式的已完成问答
 * @param signal 停止生成或卸载组件时触发的取消信号
 * @param progress 逐条接收处理步骤的回调
 */
export async function streamAnswer(
  e: Forecast,
  id: string,
  question: string,
  turns: ConversationTurn[],
  signal: AbortSignal,
  progress: (step: TraceStep) => void,
): Promise<Answer> {
  const ref = refBody(e, id)
  // 同一快照和模式下最多发送三轮。回答只取前 72 个 Unicode 码点，避免拆开代理对。
  const history = turns.slice(-3).map(({ question, result }) => ({
    ...ref,
    question,
    topic: result.topic,
    answer: Array.from(result.answer.join('\n')).slice(0, 72).join(''),
  }))
  const response = await request('/chat', { ...ref, question, history }, signal)
  for await (const event of messages(response)) {
    // 过程事件可连续出现多次，只有包含最终回答的事件才能结束本轮请求。
    if (event.step) progress(event)
    if (event.answer) return event
  }
  throw new Error('分析连接中断，请重试')
}
