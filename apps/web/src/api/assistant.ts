import { request } from './http'
import { readStream } from './sse'
import type {
  Forecast,
  ConversationTurn,
  TraceStep,
  Answer,
  Profile,
  QuestionExample,
} from '../types/api'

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

// 一轮包含一条用户问题和一条已完成的回答。窗口只限制发送量，不删除本地记录。
const historyRounds = 3
// 与后端 Turn.answer 的字符上限保持一致。这里限制的是字符数，不是模型的 Token 数。
const answerLimit = 2048

// 普通回答保留全文。超长时兼顾开头的结论和末尾的选项，避免追问“第二个”时丢掉选项。
function historyAnswer(lines: string[]) {
  // 引用只在当前回答内有效，不把旧编号发给下一轮。
  const text = lines.join('\n').replace(/【[0-9]+】/g, '')
  // 按 Unicode 码点切分，避免截断由两个 UTF-16 码元组成的字符。
  const chars = Array.from(text)
  if (chars.length <= answerLimit) return text

  const marker = '…[中间省略]…'
  const head = Math.floor((answerLimit - marker.length) / 2)
  const tail = answerLimit - marker.length - head
  return chars.slice(0, head).join('') + marker + chars.slice(-tail).join('')
}

/**
 * 提交提问，流式接收步骤并返回最终回答。
 * @param e 问答关联的场次
 * @param id 预报快照标识
 * @param question 去掉首尾空白后的问题
 * @param turns 同快照同模式的已完成问答
 * @param profile 当前浏览器保存的跨场景偏好
 * @param signal 停止生成或卸载组件时触发的取消信号
 * @param progress 逐条接收处理步骤的回调
 * @param append 追加模型本次生成的正文片段
 */
export async function streamAnswer(
  e: Forecast,
  id: string,
  question: string,
  turns: ConversationTurn[],
  profile: Profile,
  signal: AbortSignal,
  progress: (step: TraceStep) => void,
  append: (text: string) => void,
): Promise<Answer> {
  const ref = refBody(e, id)
  // 面板已筛选同场次、快照和模式。只用最后一轮的摘要，避免读回已删除的条件。
  const facts = turns.at(-1)?.result.memory
  const memory = facts && Object.keys(facts).length ? { ...ref, facts } : undefined

  // 滑动窗口只保留三轮。遇到遗忘操作时，连同可能写有旧设备的删除请求一起跳过。
  const recent = turns.slice(-historyRounds)
  let start = 0
  recent.forEach(({ result }, index) => {
    if (result.reset_history) start = index + 1
  })
  const history = recent.slice(start).map(({ question, result }) => ({
    ...ref,
    question,
    // 只标记确实完成过提取的位置，后端下次从这一轮开始整理，跳过更早的原话。
    summarized_before: result.memory_usage?.updated,
    topic: result.topic,
    // 随完整问答传回澄清状态，刷新页面后也能接着补答。
    clarification: result.clarification,
    answer: historyAnswer(result.answer),
  }))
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
    // 本次问题单独传入，避免同一条问题既出现在历史里又出现在末尾。
    { ...ref, question, history, memory, profile },
  )
}
