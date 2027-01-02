// 微软库负责 SSE 连接、字节解码和事件分隔。
import { visitHeaders } from './telemetry'
import { fetchEventSource } from '@microsoft/fetch-event-source'

/**
 * 预报和聊天共用这个 SSE 入口。微软库负责协议解析，业务回调负责更新页面。
 * T 表示最终结果，E 表示每次收到的事件。同一个请求可收到多条 E，只返回一个 T。
 * 例如预报的 E 可以是阶段号或快照，T 只能是包含快照的完整预报。
 * @param path 相对于 /api 的接口地址
 * @param signal 由页面控制取消或设置超时
 * @param receive 接收一条业务事件。进度和正文片段返回 undefined，最终事件返回 T
 * @param body 预报使用 GET，聊天使用 POST 提交问题和场次引用
 */
export async function readStream<T, E>(
  path: string,
  signal: AbortSignal,
  receive: (event: E) => T | undefined,
  body?: object,
): Promise<T> {
  // 请求可能在页面切换时已经被取消，直接退出，避免再发起连接。
  signal.throwIfAborted()
  // 每次调用都有自己的结果变量，并发请求之间不会共享进度或回答。
  let result: T | undefined
  await fetchEventSource('/api' + path, {
    signal,
    // 微软库使用浏览器的请求参数，JSON 请求体需要自行序列化。
    method: body ? 'POST' : 'GET',
    headers: body
      ? { 'Content-Type': 'application/json', ...visitHeaders() }
      : path.startsWith('/forecast/')
        ? visitHeaders()
        : undefined,
    body: body ? JSON.stringify(body) : undefined,
    // 切换标签页时保持原请求，避免恢复页面后重复生成。
    openWhenHidden: true,
    // onopen 在收到响应头时执行一次，适合检查 HTTP 状态码和响应类型。
    async onopen(response) {
      // FastAPI 在开始推流前仍能返回普通 JSON 错误，例如快照过期。
      if (!response.ok) {
        const detail = (await response.json().catch(() => ({})))?.detail
        if (typeof detail !== 'string') {
          if (response.status === 413) throw new Error('请求过大，请缩短问题。')
          if (response.status === 429) throw new Error('请求过于频繁，请稍后重试。')
        }
        throw new Error(typeof detail === 'string' ? detail : '请求失败，请重试')
      }
      // 成功时只检查响应头，把响应体留给库逐段读取。
      if (!response.headers.get('content-type')?.startsWith('text/event-stream'))
        throw new Error('响应格式错误，请重试')
    },
    // onmessage 接收按空行切分好的事件，一次网络读取可能触发多次回调。
    onmessage({ data }) {
      if (!data || signal.aborted) return
      // 库已经去掉 data: 前缀和事件分隔符，这里只解析业务 JSON。
      const event = JSON.parse(data)
      // 推流开始后 HTTP 状态码已确定，错误会通过 error 字段传递。
      if (event.error) throw new Error(event.error)
      // ??= 只在 result 为空时调用 receive，拿到最终结果后忽略后续消息。
      result ??= receive(event)
    },
    // onerror 中抛出异常会停止自动重试，防止聊天 POST 被重复提交和计费。
    onerror(error) {
      throw error
    },
  })
  // 库收到 abort 时会正常结束，需与服务端提前断开区分。
  signal.throwIfAborted()
  // 即使连接正常关闭，也必须收到最终事件，避免把半截回答写入历史。
  if (result === undefined) throw new Error('连接中断，请重试')
  return result
}
